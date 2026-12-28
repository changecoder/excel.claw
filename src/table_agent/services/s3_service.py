from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from table_agent.core.config import S3Config
from table_agent.core.logging import get_logger

logger = get_logger(__name__)


class S3Service:
    def __init__(self, config: S3Config) -> None:
        endpoint_url = config.endpoint_url
        if endpoint_url and "://" not in endpoint_url:
            endpoint_url = f"https://{endpoint_url.rstrip('/')}"
        elif endpoint_url:
            endpoint_url = endpoint_url.rstrip("/")
        client_config: dict[str, Any] = {
            "s3": {"addressing_style": "path"},
        }
        if config.user_agent:
            client_config["user_agent"] = config.user_agent
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=(
                config.access_key.get_secret_value()
                if config.access_key
                else None
            ),
            aws_secret_access_key=(
                config.secret_key.get_secret_value()
                if config.secret_key
                else None
            ),
            region_name=config.region,
            config=Config(**client_config),
        )
        self._bucket_name = config.bucket_name

    @classmethod
    def from_config(cls, config: S3Config) -> "S3Service":
        return cls(config)

    def upload_file(self, file_path: str | Path, object_name: str) -> None:
        try:
            self._client.upload_file(
                str(file_path), self._bucket_name, object_name
            )
        except (BotoCoreError, ClientError):
            logger.exception(
                "failed uploading S3 object: bucket=%s key=%s",
                self._bucket_name,
                object_name,
            )
            raise

    def download_file(self, object_name: str, file_path: str | Path) -> None:
        Path(file_path).parent.mkdir(parents=True, exist_ok=True)
        try:
            self._client.download_file(
                self._bucket_name, object_name, str(file_path)
            )
        except (BotoCoreError, ClientError):
            logger.exception(
                "failed downloading S3 object: bucket=%s key=%s",
                self._bucket_name,
                object_name,
            )
            raise

    def copy_object(self, source_name: str, destination_name: str) -> None:
        try:
            self._client.copy_object(
                Bucket=self._bucket_name,
                Key=destination_name,
                CopySource={
                    "Bucket": self._bucket_name,
                    "Key": source_name,
                },
            )
        except (BotoCoreError, ClientError):
            logger.exception(
                "failed copying S3 object: bucket=%s source=%s target=%s",
                self._bucket_name,
                source_name,
                destination_name,
            )
            raise

    def list_objects(self, prefix: str = "") -> list[str]:
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            return sorted(
                item["Key"]
                for page in paginator.paginate(
                    Bucket=self._bucket_name, Prefix=prefix
                )
                for item in page.get("Contents", [])
            )
        except (BotoCoreError, ClientError):
            logger.exception(
                "failed listing S3 objects: bucket=%s prefix=%s",
                self._bucket_name,
                prefix,
            )
            raise

    def delete_prefix(self, prefix: str) -> None:
        keys = self.list_objects(prefix)
        for offset in range(0, len(keys), 1000):
            try:
                response = self._client.delete_objects(
                    Bucket=self._bucket_name,
                    Delete={
                        "Objects": [{"Key": key} for key in keys[offset : offset + 1000]],
                        "Quiet": True,
                    },
                )
                errors = response.get("Errors", [])
                if errors:
                    raise RuntimeError(
                        f"S3 failed deleting {len(errors)} object(s) under {prefix}"
                    )
            except (BotoCoreError, ClientError):
                logger.exception(
                    "failed deleting S3 objects: bucket=%s prefix=%s",
                    self._bucket_name,
                    prefix,
                )
                raise

    def delete_object(self, object_name: str) -> None:
        try:
            self._client.delete_object(
                Bucket=self._bucket_name, Key=object_name
            )
        except (BotoCoreError, ClientError):
            logger.exception(
                "failed deleting S3 object: bucket=%s key=%s",
                self._bucket_name,
                object_name,
            )
            raise