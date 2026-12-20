from dataclasses import fields
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.models import ActionGenerator, ActionRecord, RunConfig, RunEvent, RunReport


KNOWN_ACTIONS = {
    "click",
    "double_click",
    "drag",
    "keyboard",
    "form_input",
    "resize",
    "offline",
}


def valid_config(**overrides):
    values = {
        "target_mode": "web",
        "target": "https://example.com/app",
        "action_count": 100,
        "delay_ms": 20,
        "seed": 7,
        "weights": {"click": 1},
        "exclude_selectors": [],
        "continue_on_error": False,
    }
    values.update(overrides)
    return RunConfig(**values)


def test_run_config_defaults_include_web_target_and_independent_collections():
    first = RunConfig()
    second = RunConfig()

    assert first.target_mode == "web"
    assert first.target == "http://localhost:5173"
    assert first.viewport == (1280, 800)
    assert first.action_count == 50
    assert first.delay_ms == 20
    assert first.seed == 0
    assert first.weights == {kind: 1 for kind in KNOWN_ACTIONS}
    assert first.exclude_selectors == []

    first.weights["click"] = 0
    first.exclude_selectors.append(".private")
    assert second.weights["click"] == 1
    assert second.exclude_selectors == []


def test_run_config_accepts_inclusive_action_and_delay_ranges():
    for action_count in (50, 5000):
        assert valid_config(action_count=action_count).validate() is None
    for delay_ms in (5, 200):
        assert valid_config(delay_ms=delay_ms).validate() is None


@pytest.mark.parametrize("action_count", [49, 5001, True, 50.0])
def test_run_config_rejects_invalid_action_count(action_count):
    with pytest.raises(ValueError):
        valid_config(action_count=action_count).validate()


@pytest.mark.parametrize("delay_ms", [4, 201, True, 5.0])
def test_run_config_rejects_invalid_delay(delay_ms):
    with pytest.raises(ValueError):
        valid_config(delay_ms=delay_ms).validate()


@pytest.mark.parametrize("viewport", [(0, 800), (1280, 0), (-1, 800), (1280, 800, 1)])
def test_run_config_rejects_nonpositive_or_malformed_viewport(viewport):
    with pytest.raises(ValueError):
        valid_config(viewport=viewport).validate()


@pytest.mark.parametrize(
    ("target_mode", "target"),
    [
        ("web", "ftp://example.com"),
        ("web", "file:///tmp/index.html"),
        ("web", "//example.com/path"),
        ("web", "http:///missing-host"),
        ("web", "http://example.com:99999"),
        ("web", "http://user:password@example.com"),
        ("web", "http://exa mple.com/path"),
        ("web", "http://example.com/a b"),
        ("web", "http://example.com\\\\@attacker.test"),
        ("electron", "https://localhost:9222"),
        ("electron", "http://example.com:9222"),
        ("electron", "http://192.168.1.10:9222"),
        ("electron", "http://[::]:9222"),
        ("unknown", "http://localhost"),
    ],
)
def test_run_config_rejects_unsafe_target_urls(target_mode, target):
    with pytest.raises(ValueError):
        valid_config(target_mode=target_mode, target=target).validate()


@pytest.mark.parametrize(
    ("target_mode", "target"),
    [
        ("web", "http://localhost:5173"),
        ("web", "https://example.com/path?q=1"),
        ("electron", "http://localhost:9222"),
        ("electron", "http://127.0.0.1:9222"),
        ("electron", "http://[::1]:9222"),
    ],
)
def test_run_config_accepts_safe_target_urls(target_mode, target):
    assert valid_config(target_mode=target_mode, target=target).validate() is None


@pytest.mark.parametrize(
    "weights",
    [
        {},
        {"click": 0},
        {"click": -1},
        {"click": 1, "unknown": 1},
        {"click": True},
        {"click": 1.5},
    ],
)
def test_run_config_rejects_empty_malformed_or_unknown_weights(weights):
    with pytest.raises(ValueError):
        valid_config(weights=weights).validate()


def test_run_config_allows_zero_weight_for_disabled_known_actions():
    config = valid_config(weights={"click": 2, "drag": 0})

    assert config.validate() is None
    assert config.weights == {"click": 2, "drag": 0}


def test_action_generator_rejects_weights_that_cannot_select_a_known_action():
    for weights in ({}, {"click": 0}, {"click": -1}, {"mystery": 1}, {"click": 1, "mystery": 0}):
        with pytest.raises(ValueError):
            ActionGenerator(seed=1, weights=weights)


def test_action_generator_repeats_actions_and_all_parameters_for_same_seed_and_weights():
    weights = {"click": 1, "double_click": 2, "drag": 3, "keyboard": 4, "form_input": 5, "resize": 6, "offline": 7}
    first = ActionGenerator(seed=429, weights=weights)
    second = ActionGenerator(seed=429, weights=weights)

    first_stream = [first.next_action(index) for index in range(250)]
    second_stream = [second.next_action(index) for index in range(250)]

    assert first_stream == second_stream
    assert {kind for kind, _ in first_stream} == KNOWN_ACTIONS
    assert all(isinstance(params, dict) for _, params in first_stream)
    assert all(isinstance(params, dict) and params for _, params in first_stream)


def test_action_generator_does_not_mutate_configured_weights():
    weights = {"click": 3, "drag": 0}
    ActionGenerator(seed=1, weights=weights)

    assert weights == {"click": 3, "drag": 0}


def test_action_generator_supports_large_integer_weights():
    generator = ActionGenerator(seed=1, weights={"click": 10**400, "drag": 10**400})

    assert generator.next_action(0)[0] in {"click", "drag"}


def test_shared_model_types_expose_the_required_fields():
    assert [field.name for field in fields(ActionRecord)] == [
        "index", "kind", "params", "timestamp", "result", "error"
    ]
    assert [field.name for field in fields(RunEvent)] == ["event_type", "timestamp", "payload"]
    assert [field.name for field in fields(RunReport)] == [
        "schema_version",
        "run_id",
        "started_at",
        "finished_at",
        "config",
        "status",
        "reason",
        "actions",
        "errors",
        "metrics",
        "screenshot_path",
    ]


def test_report_model_uses_independent_mutable_defaults():
    config = valid_config()
    first = RunReport(1, "one", "start", None, config, "PASSED")
    second = RunReport(1, "two", "start", None, config, "PASSED")

    first.actions.append(ActionRecord(0, "click", {}, "now", "ok", None))
    first.errors.append({"message": "failure"})
    first.metrics["latency"] = 1

    assert second.actions == []
    assert second.errors == []
    assert second.metrics == {}
