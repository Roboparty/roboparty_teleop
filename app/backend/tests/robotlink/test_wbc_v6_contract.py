"""Pin the ROS recording boundary to the inspected WBC dexhand recorder revision."""
from pathlib import Path
import ast

FIXTURES = Path(__file__).parents[1] / "fixtures/wbc_v6"


def fields(path):
    return {
        line.split()[-1]
        for line in path.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#") and line.strip() != "---"
    }


def test_probe_reads_fields_present_in_wbc_v6():
    from rp_app.robotlink import probe_worker
    definitions = fields(FIXTURES / "msg/RecordingStatus.msg")
    tree = ast.parse(Path(probe_worker.__file__).read_text())
    status_callback = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_on_status"
    )
    used = {
        node.attr for node in ast.walk(status_callback)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name) and node.value.id == "msg"
    }
    assert used <= definitions
    assert "stamp" in definitions
    assert "bool counts_final" in (FIXTURES / "msg/RecordingStatus.msg").read_text()


def test_start_stop_services_have_correlated_request_and_response():
    for name in ("StartRecording", "StopRecording"):
        request, response = (FIXTURES / f"srv/{name}.srv").read_text().split("---")
        request_fields = {line for line in request.splitlines() if line and not line.startswith("#")}
        expected = {"string request_id", "string task"} if name == "StartRecording" else {"string session_id", "string request_id"}
        assert request_fields == expected
        assert {line for line in response.splitlines() if line} == {
            "bool success", "string request_id", "string session_id", "string path", "string error"}


def test_v6_video_has_h264_packet_fields_and_no_image_dimensions():
    text = (FIXTURES / "msg/VideoPacket.msg").read_text()
    assert "bool keyframe" in text and "uint8[] data" in text
    assert "uint32 width" not in text
    assert "float64 x" in (FIXTURES / "msg/VectorSample.msg").read_text()


def test_wbc_default_capture_topics_match_app_release_quality_checks():
    import yaml
    config = yaml.safe_load((FIXTURES / "config/capture.yaml").read_text())["/**"]["ros__parameters"]
    assert config["ego_enabled"] is False
    assert config["topics"] == [
        "/joint_states", "/imu", "/action", "/tracking/current_reference",
        "/dexhand_left/cmd", "/dexhand_right/cmd",
    ]
