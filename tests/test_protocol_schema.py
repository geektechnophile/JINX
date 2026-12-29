"""A7: the client's vocabulary and schema are generated from Python, and drift fails the suite.

Two languages have to agree on the words a wire can carry. The lists live in
services/jinx_contract/vocabulary.py; scripts/gen_protocol.py writes them into the desktop app.
If someone edits one side only, the generated file stops matching and this fails.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services"))

from jinx_contract import vocabulary                                       # noqa: E402
from jinx_contract import CritiqueSet, ExpressionState, Event, ProgressItems, ToolChoice  # noqa: E402
from voice.voices import CATALOG                                          # noqa: E402

GEN = ROOT / "scripts/gen_protocol.py"
VOCAB_FILE = ROOT / "clients/desktop-ui/src/core/vocabulary.generated.ts"
SCHEMA_FILE = ROOT / "clients/desktop-ui/src/core/contract.generated.json"


def test_the_generated_client_files_are_current():
    r = subprocess.run([sys.executable, str(GEN), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, f"stale: {r.stderr.strip()}\nrun: python scripts/gen_protocol.py"


def test_the_voice_ids_the_client_knows_are_the_ones_the_voice_service_has():
    assert tuple(v.id for v in CATALOG) == vocabulary.VOICES


def test_the_wire_models_give_a_json_schema_that_names_their_fields():
    for model in (CritiqueSet, ExpressionState, ToolChoice, ProgressItems, Event):
        schema = model.model_json_schema()
        assert schema["title"] == model.__name__ and "properties" in schema
    saved = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    assert saved["source"] == "services/jinx_contract"
    assert saved["models"]["CritiqueSet"]["properties"].keys() == CritiqueSet.model_json_schema()["properties"].keys()
    assert saved["vocabulary"]["GESTURES"] == list(vocabulary.GESTURES)


def test_the_client_has_no_hand_written_copy_of_the_lists():
    """The point of A7: one source. A literal list of gestures in TypeScript would be a second one."""
    protocol = (ROOT / "clients/desktop-ui/src/core/protocol.ts").read_text(encoding="utf-8")
    assert "vocabulary.generated" in protocol
    for name in vocabulary.VOCABULARY:
        assert f"export const {name} =" not in protocol
