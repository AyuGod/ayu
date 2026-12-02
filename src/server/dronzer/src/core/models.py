"""
Data models, schemas, and enums for the DRONZER C2 & WebSocket Bridge.
"""

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Dict, Optional, Any
from pydantic import BaseModel, Field


class CommandCategory(str, Enum):
    TARGET_MANAGEMENT = "TARGET_MANAGEMENT"
    SURVEILLANCE_RECORDING = "SURVEILLANCE_RECORDING"
    MONITORING_LOGGING = "MONITORING_LOGGING"
    DATA_EXFILTRATION = "DATA_EXFILTRATION"
    REMOTE_ADB = "REMOTE_ADB"
    SYSTEM_CONTROL = "SYSTEM_CONTROL"
    HANDSHAKE = "HANDSHAKE"


class OutputType(str, Enum):
    TEXT = "text"
    JSON = "json"
    IMAGE_BASE64 = "image_base64"
    AUDIO_BASE64 = "audio_base64"
    VIDEO_BASE64 = "video_base64"
    BINARY_META = "binary_meta"


class DronzerCommandDefinition(BaseModel):
    name: str
    syntax: str
    category: CommandCategory
    description: str
    requires_arg: bool = False
    default_arg: Optional[str] = None
    output_type: OutputType = OutputType.TEXT
    is_destructive: bool = False


class TargetServerConfig(BaseModel):
    target_url: str = Field(..., description="Target server HTTP URL to receive command outputs")
    auth_header: Optional[str] = Field(default=None, description="Optional Authorization header (e.g. Bearer token)")
    custom_headers: Dict[str, str] = Field(default_factory=dict, description="Custom HTTP headers to include")
    timeout_seconds: float = Field(default=15.0, description="HTTP request timeout in seconds")
    max_retries: int = Field(default=2, description="Maximum retry attempts on network error")


class CommandOutputPayload(BaseModel):
    event: str = "dronzer_command_output"
    dispatch_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    device_id: str = "UNKNOWN-DEVICE"
    device_model: str = "Android Device"
    command: str
    category: str
    status: str = "success"
    output_type: str = "text"
    output: Any
    file_name: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class DispatchReceipt(BaseModel):
    dispatch_id: str
    command: str
    target_url: str
    http_status: int
    success: bool
    elapsed_ms: float
    response_body: Optional[str] = None
    error: Optional[str] = None
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    output: Optional[Any] = None
    output_text: Optional[str] = None
    media_path: Optional[str] = None
    device_id: Optional[str] = None
    summary: Optional[str] = None


class ExecuteCommandRequest(BaseModel):
    command: str
    arg: Optional[str] = None
    device_id: Optional[str] = None
    target_server_url: Optional[str] = None
    timeout: float = 12.0


class DispatchAllRequest(BaseModel):
    target_server_url: Optional[str] = None
    device_id: Optional[str] = None
    include_destructive: bool = False
    delay_between_commands_seconds: float = 0.25
    timeout_per_command: float = 12.0


class DeviceMetadata(BaseModel):
    device_id: str
    model: str
    brand: Optional[str] = None
    manufacturer: Optional[str] = None
    android_version: Optional[str] = None
    sdk_int: Optional[int] = None
    battery_level: Optional[int] = None
    is_charging: Optional[bool] = None
    first_seen: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    last_seen: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    ip_address: Optional[str] = None
    status: str = "online"

