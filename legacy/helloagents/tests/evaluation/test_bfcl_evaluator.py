import json

import pytest

from hello_agents.evaluation.benchmarks.bfcl import BFCLDataset, BFCLEvaluator


def test_evaluator_local_data_dir_initializes_dataset(tmp_path):
    evaluator = BFCLEvaluator(
        local_data_dir=tmp_path,
        category="simple_python",
    )

    assert evaluator.dataset.bfcl_data_dir == tmp_path
    assert evaluator.dataset.category == "simple_python"


def test_dataset_accepts_legacy_local_data_dir_alias(tmp_path):
    dataset = BFCLDataset(local_data_dir=tmp_path)

    assert dataset.bfcl_data_dir == tmp_path


def test_dataset_rejects_conflicting_directory_aliases(tmp_path):
    with pytest.raises(ValueError, match="different directories"):
        BFCLDataset(
            bfcl_data_dir=tmp_path / "official",
            local_data_dir=tmp_path / "legacy",
        )


def test_evaluator_local_data_dir_loads_bfcl_files(tmp_path):
    sample = {
        "id": "simple_python_0",
        "question": "查询 SOL 余额",
        "function": [{"name": "get_balance"}],
    }
    answer = {
        "id": "simple_python_0",
        "ground_truth": [{"get_balance": {"symbol": ["SOL"]}}],
    }
    answer_dir = tmp_path / "possible_answer"
    answer_dir.mkdir()
    (tmp_path / "BFCL_v4_simple_python.json").write_text(
        json.dumps(sample) + "\n",
        encoding="utf-8",
    )
    (answer_dir / "BFCL_v4_simple_python.json").write_text(
        json.dumps(answer) + "\n",
        encoding="utf-8",
    )

    evaluator = BFCLEvaluator(
        local_data_dir=tmp_path,
        category="simple_python",
    )

    expected_loaded = [{**sample, "ground_truth": answer["ground_truth"]}]
    assert evaluator.dataset.load() == expected_loaded


def test_evaluator_keeps_an_explicit_empty_dataset(tmp_path):
    dataset = BFCLDataset(bfcl_data_dir=tmp_path)

    evaluator = BFCLEvaluator(dataset=dataset, local_data_dir=tmp_path / "ignored")

    assert evaluator.dataset is dataset


def test_structured_extractor_is_used_instead_of_final_text():
    native_calls = [{"name": "get_balance", "arguments": {"symbol": "SOL"}}]
    seen = []

    def extract_native_trace(response):
        seen.append(response)
        return native_calls

    evaluator = BFCLEvaluator(
        dataset=BFCLDataset(bfcl_data_dir="."),
        function_call_extractor=extract_native_trace,
    )

    response = "最终回答中没有任何 JSON 工具调用"
    assert evaluator.extract_function_calls(response) == native_calls
    assert seen == [response]


def test_structured_extractor_must_return_a_list():
    evaluator = BFCLEvaluator(
        dataset=BFCLDataset(bfcl_data_dir="."),
        function_call_extractor=lambda _response: {"name": "get_balance"},
    )

    with pytest.raises(TypeError, match="must return a list"):
        evaluator.extract_function_calls("ignored")


def test_structured_extractor_rejects_non_dictionary_entries():
    evaluator = BFCLEvaluator(
        dataset=BFCLDataset(bfcl_data_dir="."),
        function_call_extractor=lambda _response: [None],
    )

    with pytest.raises(TypeError, match="entries must be dictionaries"):
        evaluator.extract_function_calls("ignored")


def test_legacy_text_json_extraction_remains_compatible():
    evaluator = BFCLEvaluator(dataset=BFCLDataset(bfcl_data_dir="."))
    calls = [{"name": "get_balance", "arguments": {"symbol": "SOL"}}]

    assert evaluator.extract_function_calls(json.dumps(calls)) == calls
    assert evaluator.extract_function_calls({"tool_calls": calls}) == []


def test_evaluate_sample_can_score_native_trace_without_text_parsing(tmp_path):
    expected = [{"get_balance": {"symbol": ["SOL"]}}]
    native_calls = [{"name": "get_balance", "arguments": {"symbol": "SOL"}}]

    class FakeAgent:
        name = "native-trace-agent"

        def run(self, _prompt):
            return {"answer": "余额查询完成", "trace": native_calls}

    evaluator = BFCLEvaluator(
        dataset=BFCLDataset(bfcl_data_dir=tmp_path),
        category="simple_python",
        function_call_extractor=lambda response: response["trace"],
    )

    result = evaluator.evaluate_sample(
        FakeAgent(),
        {
            "id": "simple_python_0",
            "question": "查询 SOL 余额",
            "function": [{"name": "get_balance"}],
            "ground_truth": expected,
        },
    )

    assert result["success"] is True
    assert result["score"] == 1.0
    assert result["predicted"] == native_calls
