import os
import tempfile
import unittest
from pathlib import Path

from roboparty_teleop.config import load_config
from roboparty_teleop.contract import (
    BODY_JOINT_NAMES,
    BodyPose,
    ControllerState,
    TeleopFrame,
    TeleopValidationError,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ContractTests(unittest.TestCase):
    def test_valid_full_frame(self):
        pose = {"position": [0, 0, 0], "quaternion_wxyz": [1, 0, 0, 0]}
        frame = TeleopFrame.from_mapping({
            "timestamp_ns": 12,
            "body": [pose] * len(BODY_JOINT_NAMES),
            "controllers": {"right": {"trigger": 0.5}},
        })
        self.assertEqual(len(frame.body), 24)
        self.assertEqual(frame.controllers["right"].trigger, 0.5)

        normalized = TeleopFrame(timestamp_ns="12", sequence="3", received_timestamp_ns="14")
        self.assertEqual((normalized.timestamp_ns, normalized.sequence, normalized.received_timestamp_ns), (12, 3, 14))

    def test_rejects_wrong_body_length(self):
        with self.assertRaises(TeleopValidationError):
            TeleopFrame(1, body=(BodyPose((0, 0, 0), (1, 0, 0, 0)),))

    def test_rejects_invalid_controller_range(self):
        with self.assertRaises(TeleopValidationError):
            ControllerState(trigger=1.1)

    def test_yaml_defaults_and_validation(self):
        config = load_config(PROJECT_ROOT / "roboparty_teleop" / "default.yaml")
        self.assertEqual(config.body_joint_names, BODY_JOINT_NAMES)
        self.assertEqual(config.quaternion_order, "wxyz")

    def test_yaml_expands_environment_variables(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "test_env.yaml"
            path.write_text(
                "outputs: []\nprocessing:\n  processors: []\ninput:\n  components: []\nsource: ${TELEOP_TEST_SOURCE}\n",
                encoding="utf-8",
            )
            os.environ["TELEOP_TEST_SOURCE"] = "xrobot"
            try:
                self.assertEqual(load_config(path).source, "pico")
            finally:
                os.environ.pop("TELEOP_TEST_SOURCE", None)


if __name__ == "__main__":
    unittest.main()
