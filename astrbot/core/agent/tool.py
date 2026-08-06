import copy
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass as std_dataclass
from dataclasses import field as std_field
from typing import Any, Generic, Literal

import jsonschema
import mcp
from deprecated import deprecated
from pydantic import Field, model_validator
from pydantic.dataclasses import dataclass

from astrbot.core.message.message_event_result import MessageEventResult

from .run_context import ContextWrapper, TContext

ParametersType = dict[str, Any]


@std_dataclass(slots=True)
class ToolOutcome:
    """Normalized result produced by any Agent tool executor.

    The three-level status model separates execution mechanics from result
    semantics and delivery, preventing falsely-completed runs.
    """

    # --- Execution status: did the tool run to completion? ---
    status: Literal[
        "success",
        "direct_sent",
        "empty",
        "failed",
        "timeout",
        "timed_out",
        "cancelled",
    ] = "empty"
    # --- Result status: is the output meaningful? ---
    result_valid: bool = False
    result_status: Literal[
        "valid",
        "empty",
        "invalid",
        "unavailable",
        "stale",
        "partial",
        "unknown",
        "unverified",
    ] = "unknown"
    # --- Delivery status: was user-visible data actually sent? ---
    delivery_status: Literal["not_applicable", "not_sent", "sent", "send_failed"] = (
        "not_applicable"
    )

    result: mcp.types.CallToolResult | None = None
    terminal: bool = False
    retryable: bool = False
    side_effect_performed: bool = False
    error_code: str = ""
    diagnostics: str = ""
    content: str = ""
    structured_content: Any | None = None
    evidence_ids: list[str] = std_field(default_factory=list)
    trace_id: str = ""
    attempt_id: str = ""
    arguments_hash: str = ""
    elapsed_ms: int = 0

    ERROR_PATTERNS = (
        "error:",
        "tool error:",
        "failed:",
    )

    UNAVAILABLE_PATTERNS = (
        "temporarily unavailable",
        "not available",
        "not configured",
        "currently unavailable",
        "api key is not configured",
        "service unavailable",
        "try again later",
    )

    def classify_result(self) -> None:
        """Classify execution and result semantics conservatively.

        Result validity remains false until the Gateway binds qualifying
        evidence to the current attempt.
        """
        self.result_valid = False
        content_lower = (self.content or "").strip().lower()

        if self.status == "direct_sent":
            self.delivery_status = "sent" if self.side_effect_performed else "not_sent"

        if self.status in {"failed", "timeout", "timed_out", "cancelled"}:
            if self.result_status != "unavailable":
                self.result_status = "invalid"
            return
        if self.status == "empty":
            self.result_status = "empty"
            return
        if self.status == "direct_sent" and not self.side_effect_performed:
            self.result_status = "invalid"
            return
        if any(pattern in content_lower for pattern in self.UNAVAILABLE_PATTERNS):
            self.result_status = "unavailable"
            return
        if any(content_lower.startswith(pattern) for pattern in self.ERROR_PATTERNS):
            self.result_status = "invalid"
            return
        if self.result_status in {
            "empty",
            "invalid",
            "unavailable",
            "stale",
            "unverified",
        }:
            return
        if not self.content and not self.structured_content:
            self.result_status = "empty"
            return
        if self.result_status != "valid":
            self.result_status = "unknown"


ToolExecResult = str | mcp.types.CallToolResult | ToolOutcome


@dataclass
class ToolSchema:
    """A class representing the schema of a tool for function calling."""

    name: str
    """The name of the tool."""

    description: str
    """The description of the tool."""

    parameters: ParametersType
    """The parameters of the tool, in JSON Schema format."""

    @model_validator(mode="after")
    def validate_parameters(self) -> "ToolSchema":
        jsonschema.validate(
            self.parameters, jsonschema.Draft202012Validator.META_SCHEMA
        )
        return self


@dataclass
class FunctionTool(ToolSchema, Generic[TContext]):
    """A callable tool, for function calling."""

    handler: (
        Callable[..., Awaitable[str | None] | AsyncGenerator[MessageEventResult, None]]
        | None
    ) = None
    """a callable that implements the tool's functionality. It should be an async function."""

    handler_module_path: str | None = None
    """
    The module path of the handler function. This is empty when the origin is mcp.
    This field must be retained, as the handler will be wrapped in functools.partial during initialization,
    causing the handler's __module__ to be functools
    """
    active: bool = True
    """
    Whether the tool is active. This field is a special field for AstrBot.
    You can ignore it when integrating with other frameworks.
    """
    is_background_task: bool = False
    """
    Declare this tool as a background-marked task. The runner-owned Gateway
    keeps the call open until the raw executor reaches a terminal outcome.
    """
    background_timeout_seconds: int = 120
    """Hard watchdog for a background-marked task."""
    background_cancellable: bool = True
    """Whether a queued or running background task can be cancelled safely."""
    background_notify: bool = True
    """Whether completion should be delivered deterministically to the requester."""

    provider: str = "astrbot"
    """Provider or subsystem that owns the tool."""

    plugin: str = ""
    """Plugin identifier that registered the tool, when applicable."""

    risk: str = "R3"
    """Policy risk level used by the capability broker."""

    read_only: bool = False
    """Whether the tool only reads data and has no external side effect."""

    idempotent: bool = False
    """Whether repeating the same call is safe."""

    resource_group: str = "plugin"
    """Scheduler resource pool used for this tool."""

    fallback_group: str = ""
    """Optional group of read-only fallback tools."""

    evidence_requirements: list[str] = Field(default_factory=list)
    """Evidence fields required before the Agent may claim completion."""

    output_schema: dict[str, Any] | None = None
    """Optional JSON Schema used to validate structured tool output."""

    timeout_seconds: float = 120.0
    """Maximum time allowed for the complete tool execution."""

    direct_send: bool = False
    """Whether a successful result may terminate the user-facing run."""

    owner_plugin_id: str = ""
    """Stable plugin identifier recorded for registration diagnostics."""

    owner_module_path: str = ""
    """Module path recorded before a plugin handler is wrapped."""

    callable_qualname: str = ""
    """Qualified handler name recorded before a plugin handler is wrapped."""

    plugin_instance_generation: int = 0
    """Generation assigned when the owning plugin instance is bound."""

    registration_source: str = ""
    """Registration path used to create this tool."""

    registration_generation: int = 0
    """Monotonic manager-local registration generation."""

    registration_schema_hash: str = ""
    """Short hash of the public schema, used only for diagnostics."""

    registration_callable_hash: str = ""
    """Short hash of the callable identity, used only for diagnostics."""

    registration_plugin_instance_hash: str = ""
    """Short hash of the bound plugin instance, used only for diagnostics."""

    registration_stale: bool = False
    """Whether this entry was superseded during plugin lifecycle handling."""

    def __repr__(self) -> str:
        return f"FuncTool(name={self.name}, parameters={self.parameters}, description={self.description})"

    async def call(self, context: ContextWrapper[TContext], **kwargs) -> ToolExecResult:
        """Run the tool with the given arguments. The handler field has priority."""
        raise NotImplementedError(
            "FunctionTool.call() must be implemented by subclasses or set a handler."
        )


@dataclass
class ToolSet:
    """A set of function tools that can be used in function calling.

    This class provides methods to add, remove, and retrieve tools, as well as
    convert the tools to different API formats (OpenAI, Anthropic, Google GenAI).
    """

    tools: list[FunctionTool] = Field(default_factory=list)

    def empty(self) -> bool:
        """Check if the tool set is empty."""
        return len(self.tools) == 0

    def add_tool(self, tool: FunctionTool) -> None:
        """Add a tool to the set.

        If a tool with the same name already exists:
        - Prefer the one that is active (active=True)
        - If both have the same active state, use the new one (overwrite)
        """
        for i, existing_tool in enumerate(self.tools):
            if existing_tool.name == tool.name:
                # Use getattr with a default of True for compatibility with tools
                # that may not define an `active` attribute (e.g., mocks).
                existing_active = bool(getattr(existing_tool, "active", True))
                new_active = bool(getattr(tool, "active", True))
                # Overwrite if new tool is active, or if existing tool is not active
                if new_active or not existing_active:
                    self.tools[i] = tool
                return
        self.tools.append(tool)

    def remove_tool(self, name: str) -> None:
        """Remove a tool by its name."""
        self.tools = [tool for tool in self.tools if tool.name != name]

    def get_tool(self, name: str) -> FunctionTool | None:
        """Get a tool by its name."""
        for tool in self.tools:
            if tool.name == name:
                return tool
        return None

    def get_light_tool_set(self) -> "ToolSet":
        """Return a light tool set with only name/description."""
        light_tools = []
        for tool in self.tools:
            if hasattr(tool, "active") and not tool.active:
                continue
            light_params = {
                "type": "object",
                "properties": {},
            }
            light_tools.append(
                FunctionTool(
                    name=tool.name,
                    parameters=light_params,
                    description=tool.description,
                    handler=None,
                )
            )
        return ToolSet(light_tools)

    def get_param_only_tool_set(self) -> "ToolSet":
        """Return a tool set with name/parameters only (no description)."""
        param_tools = []
        for tool in self.tools:
            if hasattr(tool, "active") and not tool.active:
                continue
            params = (
                copy.deepcopy(tool.parameters)
                if tool.parameters
                else {"type": "object", "properties": {}}
            )
            param_tools.append(
                FunctionTool(
                    name=tool.name,
                    parameters=params,
                    description="",
                    handler=None,
                )
            )
        return ToolSet(param_tools)

    @deprecated(reason="Use add_tool() instead", version="4.0.0")
    def add_func(
        self,
        name: str,
        func_args: list,
        desc: str,
        handler: Callable[..., Awaitable[Any]],
    ) -> None:
        """Add a function tool to the set."""
        params = {
            "type": "object",  # hard-coded here
            "properties": {},
        }
        for param in func_args:
            params["properties"][param["name"]] = {
                "type": param["type"],
                "description": param["description"],
            }
        _func = FunctionTool(
            name=name,
            parameters=params,
            description=desc,
            handler=handler,
        )
        self.add_tool(_func)

    @deprecated(reason="Use remove_tool() instead", version="4.0.0")
    def remove_func(self, name: str) -> None:
        """Remove a function tool by its name."""
        self.remove_tool(name)

    @deprecated(reason="Use get_tool() instead", version="4.0.0")
    def get_func(self, name: str) -> FunctionTool | None:
        """Get all function tools."""
        return self.get_tool(name)

    @property
    def func_list(self) -> list[FunctionTool]:
        """Get the list of function tools."""
        return self.tools

    def openai_schema(self, omit_empty_parameter_field: bool = False) -> list[dict]:
        """Convert tools to OpenAI API function calling schema format."""
        result = []
        for tool in self.tools:
            func_def = {"type": "function", "function": {"name": tool.name}}
            if tool.description:
                func_def["function"]["description"] = tool.description

            if tool.parameters is not None:
                if (
                    tool.parameters and tool.parameters.get("properties")
                ) or not omit_empty_parameter_field:
                    func_def["function"]["parameters"] = tool.parameters

            result.append(func_def)
        return result

    def anthropic_schema(self) -> list[dict]:
        """Convert tools to Anthropic API format."""
        result = []
        for tool in self.tools:
            input_schema = {"type": "object"}
            if tool.parameters:
                input_schema["properties"] = tool.parameters.get("properties", {})
                input_schema["required"] = tool.parameters.get("required", [])
            tool_def = {"name": tool.name, "input_schema": input_schema}
            if tool.description:
                tool_def["description"] = tool.description
            result.append(tool_def)
        return result

    def google_schema(self) -> dict:
        """Convert tools to Google GenAI API format."""

        def convert_schema(schema: dict) -> dict:
            """Convert schema to Gemini API format."""
            supported_types = {
                "string",
                "number",
                "integer",
                "boolean",
                "array",
                "object",
                "null",
            }
            supported_formats = {
                "string": {"enum", "date-time"},
                "integer": {"int32", "int64"},
                "number": {"float", "double"},
            }

            if "anyOf" in schema:
                return {"anyOf": [convert_schema(s) for s in schema["anyOf"]]}

            result = {}

            # Avoid side effects by not modifying the original schema
            origin_type = schema.get("type")
            target_type = origin_type

            # Compatibility fix: Gemini API expects 'type' to be a string (enum),
            # but standard JSON Schema (MCP) allows lists (e.g. ["string", "null"]).
            # We fallback to the first non-null type.
            if isinstance(origin_type, list):
                target_type = next((t for t in origin_type if t != "null"), "string")

            if target_type in supported_types:
                result["type"] = target_type
                if "format" in schema and schema["format"] in supported_formats.get(
                    result["type"],
                    set(),
                ):
                    result["format"] = schema["format"]
            else:
                result["type"] = "null"

            support_fields = {
                "title",
                "description",
                "enum",
                "minimum",
                "maximum",
                "maxItems",
                "minItems",
                "nullable",
                "required",
            }
            result.update({k: schema[k] for k in support_fields if k in schema})

            if "properties" in schema:
                properties = {}
                for key, value in schema["properties"].items():
                    prop_value = convert_schema(value)
                    if "default" in prop_value:
                        del prop_value["default"]
                    # see #5217
                    if "additionalProperties" in prop_value:
                        del prop_value["additionalProperties"]
                    properties[key] = prop_value

                if properties:
                    result["properties"] = properties

            if target_type == "array":
                items_schema = schema.get("items")
                if isinstance(items_schema, dict):
                    result["items"] = convert_schema(items_schema)
                else:
                    # Gemini requires array schemas to include an `items` schema.
                    # JSON Schema allows omitting it, so fall back to a permissive
                    # string item schema instead of emitting an invalid declaration.
                    result["items"] = {"type": "string"}

            return result

        tools = []
        for tool in self.tools:
            d: dict[str, Any] = {"name": tool.name}
            if tool.description:
                d["description"] = tool.description
            if tool.parameters:
                d["parameters"] = convert_schema(tool.parameters)
            tools.append(d)

        declarations = {}
        if tools:
            declarations["function_declarations"] = tools
        return declarations

    @deprecated(reason="Use openai_schema() instead", version="4.0.0")
    def get_func_desc_openai_style(self, omit_empty_parameter_field: bool = False):
        return self.openai_schema(omit_empty_parameter_field)

    @deprecated(reason="Use anthropic_schema() instead", version="4.0.0")
    def get_func_desc_anthropic_style(self):
        return self.anthropic_schema()

    @deprecated(reason="Use google_schema() instead", version="4.0.0")
    def get_func_desc_google_genai_style(self):
        return self.google_schema()

    def names(self) -> list[str]:
        """获取所有工具的名称列表"""
        return [tool.name for tool in self.tools]

    def merge(self, other: "ToolSet") -> None:
        """Merge another ToolSet into this one."""
        for tool in other.tools:
            self.add_tool(tool)

    def __len__(self) -> int:
        return len(self.tools)

    def __bool__(self) -> bool:
        return len(self.tools) > 0

    def __iter__(self):
        return iter(self.tools)

    def __repr__(self) -> str:
        return f"ToolSet(tools={self.tools})"

    def __str__(self) -> str:
        return f"ToolSet(tools={self.tools})"
