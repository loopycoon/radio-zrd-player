"""Run with stdlib unittest, no Docker daemon or SQL fixture."""
from copy import deepcopy
import json
import os
from pathlib import Path
import runpy
from unittest import TestCase, main
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
LOAD = runpy.run_path(str(ROOT / "scripts/station_load.py"))
GATE = runpy.run_path(str(ROOT / "scripts/station_profile_check.py"))


def plans():
    base = {
        "name": "unit",
        "services": {"db": {}, "api": {"networks": {"live": {}}},
                     **{name: {"image": name} for name in GATE["LIMITS"]}},
        "networks": {"private": {"internal": True}, "live": {"internal": True}},
        "volumes": {"socket": {}},
    }
    merged = deepcopy(base)
    for s in ("ai", "release"):
        air = s + "-air"
        merged["networks"][air] = {"internal": True}
        for vol in ("audio", "auth", "redis"):
            merged["volumes"][s + "-" + vol] = {"driver": "local", "driver_opts": {"type": "tmpfs"}}
        for name, limit in GATE["LIMITS"].items():
            service = {"image": name, "read_only": True, "cap_drop": ["ALL"],
                       "security_opt": ["no-new-privileges:true"], "restart": "unless-stopped",
                       "mem_limit": str(limit * 2**20)}
            nets = {air: {"aliases": [name]}}
            mounts = {"/air": s + "-audio"}
            if name == "redis":
                service["network_mode"] = "none"
                mounts = {"/run/zrd-redis": s + "-redis"}
            elif name == "icecast":
                nets["live"] = {}
                mounts = {"/auth": s + "-auth"}
            elif name == "liquidsoap":
                mounts.update({"/main.liq": "config", "/auth": s + "-auth"})
            else:
                nets["private"] = {}
                service["environment"] = {
                    "ZRD_STATION_ID": s, "ZRD_SPLIT_STATIONS": "1",
                    "TELEGRAM_PROXY_URL": "unix:///run/zrd-telegram/api.sock"}
                mounts.update({"/run/zrd-telegram": "socket", "/app/services": "code",
                               "/run/zrd-redis": s + "-redis"})
            if name != "redis":
                service["networks"] = nets
            service["volumes"] = [{"target": k, "source": v, "read_only": True}
                                  for k, v in mounts.items()]
            merged["services"][name + "-" + s] = service
    return base, merged


class StationLoad(TestCase):
    def test_no_lab_access_by_default(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ValueError, "lab_only"):
            LOAD["measure"](True, 1, 3)

    def test_no_amplification(self):
        for size, duration in [(0, 3), (13, 3), (1, 0), (1, 61)]:
            with self.assertRaisesRegex(ValueError, "load_bounds"):
                LOAD["measure"](False, size, duration)

    def test_mpeg_headers_on_boundaries(self):
        frame = bytes.fromhex("ff fb e4 40") + bytes(956)
        self.assertEqual(LOAD["check_frames"](bytes(950) + frame * 3), 950)
        for bad in (frame[:300], frame * 2 + bytes(100), b"<html>oops</html>",
                    frame.replace(b"\xe4", b"\xd4") * 3,
                    frame.replace(b"\x40", b"\xc0") * 3):
            with self.assertRaisesRegex(ValueError, "mpeg_headers"):
                LOAD["check_frames"](bad)

    def test_lab_transport(self):
        if not LOAD["FIXTURE"].is_file():
            self.skipTest("CC0 absent")
        report = LOAD["measure"](False, 2, 3)
        self.assertEqual(report["successful"],
                         {"release": 2, "main": 2, "ai": 2})
        self.assertEqual(report["bytes"], 720000)
        self.assertTrue(report["passed"], report)

    def test_additive_services(self):
        before, after = plans()
        raw = json.dumps(before) + "\n" + json.dumps(after)
        self.assertEqual(GATE["check"](raw), [])
        self.assertEqual(GATE["ADDITIONAL_MIB"], 2688)
        self.assertTrue(GATE["check"](raw + "\n{}"))
        self.assertTrue(GATE["check"](""))

    def test_rejects_replacement_alias_conflict_or_unsafe_plan(self):
        before, candidate = plans()
        for modify in (
            lambda c: c["services"]["db"].update(image="different"),
            lambda c: c["services"]["scheduler"].update(restart="no"),
            lambda c: c["services"]["icecast-ai"].update(ports=[8000]),
            lambda c: c["networks"]["release-air"].update(internal=False),
            lambda c: c["services"]["scheduler-release"]["environment"].clear(),
            lambda c: c["services"]["scheduler-ai"]["networks"]["ai-air"].clear(),
            lambda c: c["services"]["scheduler-ai"]["volumes"].append({"target": "/root"}),
            lambda c: c["services"]["icecast-ai"]["volumes"][0].update(source="release-auth"),
        ):
            after = deepcopy(candidate)
            modify(after)
            self.assertTrue(GATE["check"](json.dumps(before) + json.dumps(after)))


if __name__ == "__main__":
    main()
