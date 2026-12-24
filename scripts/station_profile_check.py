"""Read two Compose config JSON documents from stdin. Diagnostics only, never apply changes."""
import json
import sys

LIMITS = {"redis": 64, "icecast": 192, "scheduler": 448, "liquidsoap": 640}
EXTRA = ("release", "ai")
ADDITIONAL_MIB = sum(LIMITS.values()) * len(EXTRA)


def compare(before, combined):
    """Inspect a merged plan BEFORE the main handoff. Do not log any configuration values."""
    old = before["services"]
    services = combined["services"]
    errors = []
    if not {"db", *LIMITS} <= old.keys() or before["name"] != combined["name"]:
        errors.append("base")
    wanted = {f"{name}-{s}" for s in EXTRA for name in LIMITS}
    if services.keys() - old.keys() != wanted or any(
            services.get(k) != v for k, v in old.items()):
        errors.append("existing_services")
    for key in ("volumes", "networks", "secrets", "configs"):
        if any(combined.get(key, {}).get(k) != v for k, v in before.get(key, {}).items()):
            errors.append("existing_" + key)
    networks = combined["networks"]
    if "live" not in services["api"]["networks"]:
        errors.append("api_network")
    for net in ("live", "private"):
        if networks[net].get("internal") is not True:
            errors.append("base_network")
    for station in EXTRA:
        air = station + "-air"
        if air in before["networks"] or networks[air].get("internal") is not True:
            errors.append(air)
        for suffix in ("audio", "redis", "auth"):
            volume = station + "-" + suffix
            spec = combined["volumes"][volume]
            if (volume in before["volumes"] or spec.get("external")
                    or spec.get("driver") != "local"
                    or spec["driver_opts"].get("type") != "tmpfs"):
                errors.append(volume)
        for name, limit in LIMITS.items():
            key = f"{name}-{station}"
            spec = services[key]
            if (spec["image"] != old[name]["image"] or spec.get("ports")
                    or spec.get("privileged") or spec.get("cap_add")
                    or spec.get("read_only") is not True
                    or "ALL" not in spec.get("cap_drop", [])
                    or "no-new-privileges:true" not in spec.get("security_opt", [])
                    or spec.get("restart") != "unless-stopped"
                    or int(spec["mem_limit"]) != limit * 2**20):
                errors.append(key + "_limits")
            nets = spec.get("networks", {})
            expected = {"redis": set(), "liquidsoap": {air}, "icecast": {air, "live"},
                        "scheduler": {air, "private"}}[name]
            if set(nets) != expected or spec.get("network_mode") != (
                    "none" if name == "redis" else None):
                errors.append(key + "_network")
            if name in ("scheduler", "icecast") and name not in nets[air]["aliases"]:
                errors.append(key + "_alias")
            mounts = {vol["target"]: vol for vol in spec.get("volumes", [])}
            require = {"redis": {"/run/zrd-redis": "redis"}, "icecast": {"/auth": "auth"},
                       "scheduler": {"/air": "audio", "/run/zrd-redis": "redis"},
                       "liquidsoap": {"/air": "audio", "/auth": "auth"}}[name]
            additional = {"scheduler": {"/run/zrd-telegram", "/app/services"},
                          "liquidsoap": {"/main.liq"}}.get(name, set())
            if (set(mounts) != set(require) | additional
                    or any(mounts[path].get("read_only") is not True for path in additional)
                    or any(mounts[path]["source"] != f"{station}-{suffix}"
                           for path, suffix in require.items())):
                errors.append(key + "_volume")
            if name == "scheduler":
                env = spec["environment"]
                proxy = mounts["/run/zrd-telegram"]
                if (env.get("ZRD_STATION_ID") != station
                        or station == "release" and env.get("ZRD_SPLIT_STATIONS") != "1"
                        or env.get("TELEGRAM_PROXY_URL") != "unix:///run/zrd-telegram/api.sock"
                        or proxy.get("source") != "socket" or proxy.get("read_only") is not True
                        or mounts["/app/services"].get("read_only") is not True):
                    errors.append(key + "_settings")
    return errors


def check(raw):
    try:
        decoder = json.JSONDecoder()
        old, end = decoder.raw_decode(raw.lstrip())
        combined = json.loads(raw.lstrip()[end:])
        return compare(old, combined)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return ["invalid_plan"]


if __name__ == "__main__":
    source = sys.stdin.read(8_388_609)
    blocked = check(source) if len(source) <= 8_388_608 else ["oversize"]
    print(json.dumps({"additional_limits_mib": ADDITIONAL_MIB, "blockers": blocked}))
    raise SystemExit(bool(blocked))
