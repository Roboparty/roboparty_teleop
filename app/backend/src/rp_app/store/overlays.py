"""Immutable runtime configuration overlays for rp_teleop without editing repository files."""

from __future__ import annotations

import copy
from dataclasses import dataclass
import hashlib
import ipaddress
import json
from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET

import yaml


PATH_KEYS = ("robot", "hands", "body", "controller", "dexpilot", "dj06", "gamepad", "recording")
TASK_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
DEVICE_CONFIGS = {
    "pnlink": "configs/teleop/pnlink.yaml",
    "pico": "configs/teleop/pico.yaml",
}


@dataclass(frozen=True)
class OverlayResult:
    config_hash: str
    overlay_dir: Path
    config_path: Path
    recording_path: Path
    performance_dir: Path
    preview_port: int
    transition_ms: int


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected YAML mapping in {path}")
    return data


def build_teleop_overlay(
    *,
    teleop_dir: Path,
    overlays_root: Path,
    device: str,
    task: str,
    performance_dir: Path | None = None,
    pn_overrides: dict[str, Any] | None = None,
) -> OverlayResult:
    """Create an immutable overlay directory with absolute references and per-batch task."""
    if device not in DEVICE_CONFIGS:
        raise ValueError(f"Unsupported device: {device}")
    clean_task = (task or "teleop").strip()
    if not TASK_PATTERN.match(clean_task):
        raise ValueError("任务名仅允许字母, 数字, 下划线和短横线 (1-64 字符)")

    baseline = (teleop_dir / DEVICE_CONFIGS[device]).resolve()
    if not baseline.is_file():
        raise FileNotFoundError(f"Baseline teleop config missing: {baseline}")
    base_dir = baseline.parent
    doc = copy.deepcopy(_load_yaml(baseline))

    # Resolve all top-level relative references to repository absolute paths.
    for key in PATH_KEYS:
        val = doc.get(key)
        if isinstance(val, str) and key != "recording":
            doc[key] = str((base_dir / val).resolve())

    # Resolve pn.provider.path if present.
    pn = doc.get("pn")
    if isinstance(pn, dict):
        provider = pn.get("provider")
        if isinstance(provider, dict) and isinstance(provider.get("path"), str):
            provider["path"] = str((base_dir / provider["path"]).resolve())
        if pn_overrides:
            if "server_ip" in pn_overrides:
                pn["server_ip"] = str(pn_overrides["server_ip"])
            if "server_port" in pn_overrides:
                pn["server_port"] = int(pn_overrides["server_port"])
            if "local_ip" in pn_overrides:
                net = pn.setdefault("network", {})
                net["local_ip"] = str(pn_overrides["local_ip"])

    # Resolve performance_dir so B3 always knows where JSON telemetry logs live.
    logging_cfg = doc.setdefault("logging", {})
    if not isinstance(logging_cfg, dict):
        logging_cfg = doc["logging"] = {}
    resolved_perf_dir = (
        performance_dir.resolve()
        if performance_dir is not None
        else (base_dir / str(logging_cfg.get("performance_dir", "../../logs/performance"))).resolve()
    )
    logging_cfg["performance"] = True
    logging_cfg["performance_dir"] = str(resolved_perf_dir)

    # Load baseline recording.yaml and apply the batch task name.
    rec_raw = doc.get("recording")
    if isinstance(rec_raw, str):
        rec_doc = copy.deepcopy(_load_yaml((base_dir / rec_raw).resolve()))
    elif isinstance(rec_raw, dict):
        rec_doc = copy.deepcopy(rec_raw)
    else:
        rec_doc = {}
    rec_doc["task"] = clean_task

    vis = doc.get("visualization") or {}
    preview_port = int(vis.get("port", 8083 if device == "pnlink" else 8082))
    transitions = (doc.get("runtime") or {}).get("transition_ms") or {}
    transition_ms = max(
        int(float(transitions.get("body", 2000))),
        int(float(transitions.get("left", 300))),
        int(float(transitions.get("right", 300))),
    )

    fingerprint_payload = json.dumps(
        {"baseline": str(baseline), "doc": doc, "recording": rec_doc},
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
    config_hash = hashlib.sha256(fingerprint_payload).hexdigest()[:16]

    overlay_dir = (overlays_root / config_hash).resolve()
    overlay_dir.mkdir(parents=True, exist_ok=True)
    recording_path = overlay_dir / "recording.yaml"
    config_path = overlay_dir / f"{device}.yaml"
    doc["recording"] = str(recording_path)

    if not recording_path.exists():
        recording_path.write_text(
            yaml.safe_dump(rec_doc, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
    if not config_path.exists():
        header = f"# Auto-generated immutable overlay ({config_hash}) from {baseline}\n"
        config_path.write_text(
            header + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
    manifest_path = overlay_dir / "manifest.json"
    if not manifest_path.exists():
        manifest_path.write_text(
            json.dumps(
                {"hash": config_hash, "device": device, "task": clean_task, "baseline": str(baseline)},
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    return OverlayResult(
        config_hash=config_hash,
        overlay_dir=overlay_dir,
        config_path=config_path,
        recording_path=recording_path,
        performance_dir=resolved_perf_dir,
        preview_port=preview_port,
        transition_ms=transition_ms,
    )


def build_dds_overlay(
    *,
    teleop_dir: Path,
    overlays_root: Path,
    interface_ip: str,
) -> Path:
    """Write a FastDDS XML overlay binding UDPv4 interfaceWhiteList to interface_ip."""
    validated_ip = str(ipaddress.IPv4Address(interface_ip.strip()))
    template = (teleop_dir / "configs" / "ros" / "fastdds_robot_link.xml").resolve()
    if not template.is_file():
        raise FileNotFoundError(f"FastDDS template missing: {template}")

    ET.register_namespace("", "http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles")
    tree = ET.parse(template)
    addresses = [el for el in tree.iter() if el.tag.rsplit("}", 1)[-1] == "address"]
    if not addresses:
        raise ValueError("FastDDS template contains no <address> element")
    for el in addresses:
        el.text = validated_ip

    digest = hashlib.sha256(f"{template}:{validated_ip}".encode("utf-8")).hexdigest()[:12]
    target_dir = (overlays_root / f"dds_{digest}").resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "fastdds_robot_link.xml"
    if not target.exists():
        tree.write(target, encoding="utf-8", xml_declaration=True)
    return target
