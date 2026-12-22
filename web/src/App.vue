<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";

type AgentEvent = {
  type: "thought" | "action" | "observation" | "error" | "final";
  text?: string;
  tool?: string;
  input?: Record<string, unknown>;
};

type ConversationMessage = {
  id: number;
  role: "user" | "assistant";
  content: string;
  status: "streaming" | "done" | "error" | "cancelled";
  events: AgentEvent[];
};

type ConnectionState = "checking" | "online" | "offline";

const messages = ref<ConversationMessage[]>([]);
const draft = ref("");
const isSending = ref(false);
const connectionState = ref<ConnectionState>("checking");
const conversationPane = ref<HTMLElement | null>(null);
const composer = ref<HTMLTextAreaElement | null>(null);
let activeController: AbortController | null = null;
let healthCheckTimer: number | undefined;
let nextMessageId = 0;

const connectionLabel = computed(() => {
  if (connectionState.value === "online") return "Agent 已连接";
  if (connectionState.value === "checking") return "正在检查连接";
  return "Agent 暂不可用";
});

const suggestions = [
  {
    icon: "fx",
    title: "解释一段公式",
    prompt: "请帮我解释 Excel 中常见的查找公式，并举例说明。",
  },
  {
    icon: "↗",
    title: "整理数据思路",
    prompt: "我有一份杂乱的表格数据，整理前应该先检查哪些问题？",
  },
  {
    icon: "⌕",
    title: "搜索最新资料",
    prompt: "帮我搜索 Excel 最近有哪些值得关注的新功能。",
  },
];

function scrollToLatest() {
  nextTick(() => {
    const pane = conversationPane.value;
    if (pane) pane.scrollTo({ top: pane.scrollHeight, behavior: "smooth" });
  });
}

watch(messages, scrollToLatest, { deep: true });

async function checkConnection() {
  try {
    const response = await fetch("/health", {
      signal: AbortSignal.timeout(2500),
    });
    connectionState.value = response.ok ? "online" : "offline";
  } catch {
    connectionState.value = "offline";
  }
}

function applyAgentEvent(message: ConversationMessage, event: AgentEvent) {
  if (event.type === "final") {
    message.content = event.text ?? "";
    message.status = "done";
    return;
  }
  message.events.push(event);
}

function handleFrame(frame: string, message: ConversationMessage): boolean {
  const data = frame
    .split("\n")
    .filter((line) => line.startsWith("data:"))
    .map((line) => line.slice(5).replace(/^ /, ""))
    .join("\n");

  if (!data) return false;
  if (data.trim() === "[DONE]") return true;

  try {
    const event = JSON.parse(data) as AgentEvent;
    applyAgentEvent(message, event);
  } catch {
    message.events.push({ type: "error", text: "收到无法解析的服务端事件。" });
  }
  return false;
}

async function sendMessage(text = draft.value) {
  const prompt = text.trim();
  if (!prompt || isSending.value) return;

  const history = messages.value
    .filter((message) => message.status === "done")
    .map(({ role, content }) => ({ role, content }));

  messages.value.push({
    id: nextMessageId++,
    role: "user",
    content: prompt,
    status: "done",
    events: [],
  });
  const assistantMessage: ConversationMessage = {
    id: nextMessageId++,
    role: "assistant",
    content: "",
    status: "streaming",
    events: [],
  };
  messages.value.push(assistantMessage);
  draft.value = "";
  isSending.value = true;
  activeController = new AbortController();

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify({ prompt, history }),
      signal: activeController.signal,
    });

    if (!response.ok) {
      const detail = await response.text();
      throw new Error(detail || `请求失败（${response.status}）`);
    }
    if (!response.body) throw new Error("浏览器无法读取服务端流式响应。");

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finished = false;

    while (!finished) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, "\n");

      let frameEnd = buffer.indexOf("\n\n");
      while (frameEnd !== -1) {
        const frame = buffer.slice(0, frameEnd);
        buffer = buffer.slice(frameEnd + 2);
        if (handleFrame(frame, assistantMessage)) {
          finished = true;
          break;
        }
        frameEnd = buffer.indexOf("\n\n");
      }

      if (done) {
        if (buffer.trim()) handleFrame(buffer, assistantMessage);
        finished = true;
      }
    }

    if (assistantMessage.status === "streaming")
      assistantMessage.status = "done";
    connectionState.value = "online";
  } catch (error) {
    if (activeController?.signal.aborted) {
      assistantMessage.status = "cancelled";
    } else {
      assistantMessage.status = "error";
      assistantMessage.events.push({
        type: "error",
        text: error instanceof Error ? error.message : "请求失败，请稍后重试。",
      });
      connectionState.value = "offline";
    }
  } finally {
    isSending.value = false;
    activeController = null;
    composer.value?.focus();
  }
}

function stopMessage() {
  activeController?.abort();
}

function startNewConversation() {
  if (isSending.value) stopMessage();
  messages.value = [];
  draft.value = "";
  nextTick(() => composer.value?.focus());
}

function handleComposerKeydown(event: KeyboardEvent) {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    void sendMessage();
  }
}

function handleGlobalKeydown(event: KeyboardEvent) {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    startNewConversation();
  }
}

function eventLabel(event: AgentEvent) {
  if (event.type === "thought") return "思考";
  if (event.type === "action") return "调用工具";
  if (event.type === "observation") return "工具结果";
  return "提示";
}

function eventText(event: AgentEvent) {
  if (event.type === "action") {
    const input = event.input ? ` · ${JSON.stringify(event.input)}` : "";
    return `${event.tool ?? "工具"}${input}`;
  }
  return event.text ?? "";
}

onMounted(() => {
  window.addEventListener("keydown", handleGlobalKeydown);
  void checkConnection();
  healthCheckTimer = window.setInterval(() => void checkConnection(), 15000);
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", handleGlobalKeydown);
  window.clearInterval(healthCheckTimer);
  activeController?.abort();
});
</script>

<template>
  <div class="workspace">
    <aside class="sidebar" aria-label="工作区">
      <div class="sidebar-main">
        <a
          class="brand"
          href="#"
          aria-label="Excel Claw 首页"
          @click.prevent="startNewConversation"
        >
          <span class="brand-mark" aria-hidden="true"
            ><i></i><i></i><i></i
          ></span>
          <span class="brand-name">excel<span>.</span>claw</span>
        </a>

        <button
          class="new-chat-button"
          type="button"
          @click="startNewConversation"
        >
          <span class="plus-icon" aria-hidden="true">+</span>
          <span>新建对话</span>
          <kbd>⌘ K</kbd>
        </button>

        <div class="sidebar-section-label">工作台</div>
        <button
          class="sidebar-link sidebar-link-active"
          type="button"
          @click="startNewConversation"
        >
          <span class="sidebar-link-icon" aria-hidden="true">◷</span>
          <span>当前对话</span>
        </button>
      </div>

      <div class="sidebar-foot">
        <div
          class="connection-indicator"
          :class="`is-${connectionState}`"
          aria-hidden="true"
        ></div>
        <div>
          <div class="sidebar-status-title">{{ connectionLabel }}</div>
          <div class="sidebar-status-detail">本地 Agent · 127.0.0.1:8000</div>
        </div>
        <span
          class="status-pulse"
          :class="`is-${connectionState}`"
          aria-hidden="true"
        ></span>
      </div>
    </aside>

    <main class="main-panel">
      <header class="topbar">
        <div class="breadcrumb">
          <span>工作台</span><span class="breadcrumb-divider">/</span
          ><strong>新对话</strong>
        </div>
        <div class="topbar-meta">
          <span class="api-label"
            ><span class="api-dot"></span> API <code>/api/chat</code></span
          >
          <button
            class="icon-button clear-button"
            type="button"
            title="清空当前对话"
            aria-label="清空当前对话"
            :disabled="messages.length === 0 || isSending"
            @click="startNewConversation"
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="M4 6h12M8 6V4h4v2m2 0-.7 10H6.7L6 6m2.5 3v4m3-4v4" />
            </svg>
          </button>
        </div>
      </header>

      <section
        ref="conversationPane"
        class="conversation-pane"
        aria-label="对话内容"
      >
        <div v-if="messages.length === 0" class="welcome-state">
          <div class="welcome-eyebrow">
            <span class="eyebrow-line"></span> YOUR SPREADSHEET SIDEKICK
          </div>
          <h1>把表格难题，<br /><span>一件件理清。</span></h1>
          <p class="welcome-copy">
            从公式和数据整理，到搜索资料与分析思路。<br
              class="desktop-break"
            />描述你正在处理的事情，我们一起开始。
          </p>

          <div class="suggestion-list" aria-label="试试这些问题">
            <button
              v-for="suggestion in suggestions"
              :key="suggestion.title"
              class="suggestion-item"
              type="button"
              :disabled="isSending"
              @click="sendMessage(suggestion.prompt)"
            >
              <span class="suggestion-icon" aria-hidden="true">{{
                suggestion.icon
              }}</span>
              <span class="suggestion-title">{{ suggestion.title }}</span>
              <span class="suggestion-arrow" aria-hidden="true">↗</span>
            </button>
          </div>
          <div
            v-if="connectionState === 'offline'"
            class="offline-note"
            role="status"
          >
            无法连接本地 Agent，请先启动 excel.claw 后端。
          </div>
        </div>

        <div
          v-else
          class="message-list"
          role="log"
          aria-live="polite"
          aria-relevant="additions text"
        >
          <article
            v-for="message in messages"
            :key="message.id"
            class="message-row"
            :class="`message-${message.role}`"
          >
            <div
              v-if="message.role === 'assistant'"
              class="assistant-avatar"
              aria-hidden="true"
            >
              <span class="avatar-mark">e</span>
            </div>
            <div class="message-column">
              <div class="message-meta">
                <span class="message-author">{{
                  message.role === "user" ? "你" : "Excel Claw"
                }}</span>
                <span v-if="message.status === 'streaming'" class="live-label"
                  ><i></i> 正在处理</span
                >
                <span
                  v-else-if="message.status === 'cancelled'"
                  class="message-state"
                  >已停止</span
                >
              </div>

              <div v-if="message.role === 'user'" class="user-bubble">
                {{ message.content }}
              </div>
              <div v-else class="assistant-content">
                <details
                  v-if="message.events.length"
                  class="agent-trace"
                  :open="message.status === 'streaming'"
                >
                  <summary>
                    <span class="trace-chevron" aria-hidden="true">›</span
                    >执行过程
                    <span class="trace-count">{{ message.events.length }}</span>
                  </summary>
                  <div class="trace-events">
                    <div
                      v-for="(event, eventIndex) in message.events"
                      :key="eventIndex"
                      class="trace-event"
                      :class="`trace-${event.type}`"
                    >
                      <span class="trace-event-icon" aria-hidden="true">{{
                        event.type === "action"
                          ? "↗"
                          : event.type === "observation"
                            ? "↳"
                            : event.type === "error"
                              ? "!"
                              : "·"
                      }}</span>
                      <div class="trace-event-body">
                        <span class="trace-event-label">{{
                          eventLabel(event)
                        }}</span>
                        <span class="trace-event-text">{{
                          eventText(event)
                        }}</span>
                      </div>
                    </div>
                  </div>
                </details>

                <p v-if="message.content" class="assistant-answer">
                  {{ message.content }}
                </p>
                <div
                  v-else-if="message.status === 'streaming'"
                  class="thinking-indicator"
                >
                  <span></span><span></span><span></span><em>正在整理答案</em>
                </div>
                <div
                  v-else-if="message.status === 'cancelled'"
                  class="cancelled-note"
                >
                  本次回答已中止。
                </div>
              </div>
            </div>
          </article>
        </div>
      </section>

      <footer class="composer-area">
        <form class="composer" @submit.prevent="sendMessage()">
          <textarea
            ref="composer"
            v-model="draft"
            rows="1"
            aria-label="输入你的问题"
            placeholder="说说你想解决什么……"
            :disabled="isSending"
            @keydown="handleComposerKeydown"
          ></textarea>
          <div class="composer-toolbar">
            <span class="composer-hint"
              ><kbd>↵</kbd> 发送 <span class="hint-divider">·</span>
              <kbd>⇧ ↵</kbd> 换行</span
            >
            <button
              v-if="isSending"
              class="send-button stop-button"
              type="button"
              title="停止生成"
              aria-label="停止生成"
              @click="stopMessage"
            >
              <span class="stop-square" aria-hidden="true"></span
              ><span>停止</span>
            </button>
            <button
              v-else
              class="send-button"
              type="submit"
              :disabled="!draft.trim()"
              title="发送消息"
              aria-label="发送消息"
            >
              <span>发送</span
              ><span class="send-arrow" aria-hidden="true">↑</span>
            </button>
          </div>
        </form>
        <div class="composer-caption">
          Agent 可能会出错。重要信息请核实后再使用。
        </div>
      </footer>
    </main>
  </div>
</template>
