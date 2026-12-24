"""Values shared by database mappings, API contracts and adapters."""

from typing import Literal

ProviderKind = Literal[
    "openai_compatible",
    "openai",
    "anthropic",
    "gemini",
    "deepseek",
    "openrouter",
    "ollama",
    "lmstudio",
]
OpenListAuthMode = Literal["token", "password"]
RemoteStorageKind = Literal["webdav", "http_put"]
BackupTrigger = Literal["manual", "scheduled"]
BackupStatus = Literal["ready", "failed", "pruned"]
VerificationStatus = Literal["valid", "invalid"]
RemoteSyncStatus = Literal["synced", "failed"]
