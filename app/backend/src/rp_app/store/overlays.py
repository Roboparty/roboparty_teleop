"""Immutable runtime configuration overlays for rp_teleop without editing repository files."""

from __future__ import annotations

import copy
from dataclasses import dataclass
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
import xml.etree.ElementTree as ET

import yaml


PATH_KEYS = ("robot", "hands", "body", "controller", "dexpilot", "dj06", "gamepad")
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


def _write_text_once(path: Path, content: str) -> None:
    """Write an immutable text file atomically if it does not already exist."""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _resolve_teleop_doc(
    doc: dict[str, Any],
    *,
    base_dir: Path,
    performance_dir: Path | None,
    pn_overrides: dict[str, Any] | None,
) -> Path:
    """Resolve relative paths, apply PN overrides, and configure performance telemetry logging."""
    for key in PATH_KEYS:
        val = doc.get(key)
        if isinstance(val, str):
            doc[key] = str((base_dir / val).resolve())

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
    return resolved_perf_dir


def _resolve_recording_doc(doc: dict[str, Any], *, base_dir: Path, task: str) -> dict[str, Any]:
    """Load baseline recording config and override its batch task name."""
    rec_raw = doc.get("recording")
    if isinstance(rec_raw, str):
        rec_doc = copy.deepcopy(_load_yaml((base_dir / rec_raw).resolve()))
    elif isinstance(rec_raw, dict):
        rec_doc = copy.deepcopy(rec_raw)
    else:
        rec_doc = {}
    rec_doc["task"] = task
    return rec_doc


def _extract_runtime_hints(doc: dict[str, Any], *, device: str) -> tuple[int, int]:
    vis = doc.get("visualization") or {}
    preview_port = int(vis.get("port", 8083 if device == "pnlink" else 8082))
    transitions = (doc.get("runtime") or {}).get("transition_ms") or {}
    transition_ms = max(
        int(float(transitions.get("body", 2000))),
        int(float(transitions.get("left", 300))),
        int(float(transitions.get("right", 300))),
    )
    return preview_port, transition_ms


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

    resolved_perf_dir = _resolve_teleop_doc(
        doc,
        base_dir=base_dir,
        performance_dir=performance_dir,
        pn_overrides=pn_overrides,
    )
    rec_doc = _resolve_recording_doc(doc, base_dir=base_dir, task=clean_task)
    preview_port, transition_ms = _extract_runtime_hints(doc, device=device)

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

    _write_text_once(
        recording_path,
        yaml.safe_dump(rec_doc, sort_keys=False, allow_unicode=True),
    )
    header = f"# Auto-generated immutable overlay ({config_hash}) from {baseline}\n"
    _write_text_once(
        config_path,
        header + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True),
    )
    _write_text_once(
        overlay_dir / "manifest.json",
        json.dumps(
            {"hash": config_hash, "device": device, "task": clean_task, "baseline": str(baseline)},
            indent=2,
            ensure_ascii=False,
        ),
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

    rendered_bytes = ET.tostring(tree.getroot(), encoding="utf-8", xml_declaration=True)
    digest = hashlib.sha256(rendered_bytes).hexdigest()[:12]
    target_dir = (overlays_root / f"dds_{digest}").resolve()
    target = target_dir / "fastdds_robot_link.xml"
    _write_text_once(target, rendered_bytes.decode("utf-8"))
    return target
