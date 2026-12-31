"""MCP prompt arguments for exploring a parallel guide."""

import anyio
import pytest

pytest.importorskip("mcp")

from mcp import Client, MCPError  # noqa: E402
from mcp.types import INVALID_PARAMS  # noqa: E402

from flexure_designer_gen3 import mcp_server  # noqa: E402


def session(script):
    async def main():
        async with Client(mcp_server.build_server()) as client:
            return await script(client)

    return anyio.run(main)


def prompt_text(result):
    return "\n".join(
        message.content.text
        for message in result.messages
        if getattr(message.content, "text", None) is not None
    )


def test_explore_parallel_guide_prompt_lists_and_applies_string_arguments():
    async def script(client):
        listing = await client.list_prompts()
        default = await client.get_prompt("explore_parallel_guide")
        custom = await client.get_prompt(
            "explore_parallel_guide",
            arguments={
                "budget": "2",
                "widths_mm": "0.8,0.6,0.4",
                "max_force_n": "4",
                "max_stress_mpa": "120",
            },
        )
        return listing, prompt_text(default), prompt_text(custom)

    listing, default, custom = session(script)
    assert "explore_parallel_guide" in {prompt.name for prompt in listing.prompts}
    assert "0.7, 0.45, 0.4" in default
    assert "Reject stale or incomplete evidence" in default
    assert "0.8" in custom and "0.6" in custom and "0.4" not in custom
    assert "4.0 N" in custom
    assert "120.0 MPa" in custom


@pytest.mark.parametrize(
    "overrides",
    [
        {"budget": "-1"},
        {"budget": "NaN"},
        {"budget": "1.5"},
        {"budget": "4"},
        {"widths_mm": "0.8,0.8"},
        {"max_force_n": "-1"},
        {"max_stress_mpa": "NaN"},
    ],
)
def test_explore_parallel_guide_rejects_invalid_arguments(overrides):
    async def script(client):
        arguments = {
            "budget": "2",
            "widths_mm": "0.8,0.6,0.4",
            "max_force_n": "4",
            "max_stress_mpa": "120",
        }
        arguments.update(overrides)
        with pytest.raises(MCPError) as error:
            await client.get_prompt("explore_parallel_guide", arguments=arguments)
        assert error.value.error.code == -32602

    session(script)


def test_explore_parallel_guide_unknown_argument_is_invalid_params_and_not_advertised():
    async def script(client):
        listing = await client.list_prompts()
        prompt = next(item for item in listing.prompts if item.name == "explore_parallel_guide")
        with pytest.raises(MCPError) as error:
            await client.get_prompt("explore_parallel_guide", arguments={"max_force": "1"})
        return prompt, error.value

    prompt, error = session(script)
    assert {argument.name for argument in prompt.arguments} == {
        "widths_mm",
        "budget",
        "max_force_n",
        "max_stress_mpa",
    }
    assert error.code == INVALID_PARAMS
    assert "max_force" in error.message and "Unknown" in error.message
