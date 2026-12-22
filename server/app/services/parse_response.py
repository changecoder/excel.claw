import re, json

def parse_response(text):
    final_match = re.search(r"Final Answer:\s*(.*)", text, re.DOTALL)
    if final_match:
        return {"type": "final", "answer": final_match.group(1).strip()}
    
    action_match = re.search(r"Action:\s*(\w+)", text)
    input_match = re.search(r"Action Input:\s*(\{.*\})", text, re.DOTALL)
    
    if not action_match:
        return {"type": "error", "raw": text}
    
    action_input = {}
    if input_match:
        try:
            action_input = json.loads(input_match.group(1))
        except json.JSONDecodeError:
            action_input = {}
    
    return {"type": "action", "action": action_match.group(1), "input": action_input}