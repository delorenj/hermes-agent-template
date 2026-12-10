#!/usr/bin/env python3
"""Preview or apply fleet-owned missions to unsteered static Hindsight banks."""
import argparse
import json
import os
from pathlib import Path
import shlex
import sys
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

MISSION_KEYS = ("retain_mission", "reflect_mission", "observations_mission")


def request(method, url, key, body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = "Bearer " + key
    try:
        with urlopen(Request(url, data=data, headers=headers, method=method), timeout=10) as response:
            status, raw = response.status, response.read()
    except HTTPError as exc:
        status, raw = exc.code, exc.read()
    if status == 404 and method == "GET":
        return None
    if not 200 <= status < 300:
        raise RuntimeError(f"{method} returned HTTP {status}")
    return json.loads(raw) if raw else {}


def profile_key(profile, config):
    if config.get("apiKey") or config.get("api_key"):
        return config.get("apiKey") or config.get("api_key")
    # Hermes loads the profile dotenv over its inherited environment.
    env = profile / ".env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            if line.lstrip().startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip().removeprefix("export ") == "HINDSIGHT_API_KEY":
                parts = shlex.split(value, comments=True)
                return parts[0] if parts else ""
    return os.environ.get("HINDSIGHT_API_KEY", "")


def template_for(profile, value):
    path = Path(os.path.expandvars(os.path.expanduser(value)))
    if not path.is_absolute():
        path = profile / path
    manifest = json.loads(path.read_text())
    bank = manifest.get("bank") if isinstance(manifest, dict) else None
    if not isinstance(bank, dict) or not any(bank.get(k) for k in MISSION_KEYS):
        raise ValueError("template must declare a bank mission")
    return manifest


def steer(home, names=None, apply=False, transport=request):
    root = Path(home) / "profiles"
    if names and any(Path(name).name != name or name in (".", "..") for name in names):
        raise ValueError("invalid profile name")
    profiles = sorted(root.iterdir())
    missing = set(names or ()) - {p.name for p in profiles}
    if missing:
        raise ValueError("unknown profiles: " + ", ".join(sorted(missing)))
    groups, rows = {}, []
    for profile in profiles:
        try:
            if profile.parent != root or profile.name in (".", ".."):
                raise ValueError("invalid profile name")
            path = profile / "hindsight/config.json"
            if not path.is_file():
                if names:
                    raise ValueError("missing hindsight config")
                continue
            config = json.loads(path.read_text())
            bank = config.get("bank_id")
            if not bank:
                continue
            url = (config.get("api_url") or os.environ.get("HINDSIGHT_API_URL") or "").rstrip("/")
            if not url:
                raise ValueError("missing api_url")
            mission = {key: config[value] for key, value in (("reflect_mission", "bank_mission"), ("retain_mission", "bank_retain_mission")) if config.get(value)}
            template = template_for(profile, config["bank_template"]) if config.get("bank_template") else None
            desired = template["bank"] if template else mission
            identity = (url, bank)
            groups.setdefault(identity, []).append((profile, config, mission, template, desired))
        except Exception as exc:
            if not names or profile.name in names:
                rows.append(dict(profile=profile.name, bank="", state="error", action=str(exc)))
    for (url, bank), members in groups.items():
        if names and not any(m[0].name in names for m in members):
            continue
        profile, config, mission, template, desired = members[0]
        row = dict(profile=",".join(m[0].name for m in members), bank=bank)
        try:
            signatures = {json.dumps([m[2], {k: m[4].get(k) for k in MISSION_KEYS}], sort_keys=True) for m in members}
            if len(signatures) > 1 or len({json.dumps(m[3], sort_keys=True) for m in members}) > 1:
                row.update(state="conflict", action="skip conflicting declarations")
                rows.append(row)
                continue
            key = profile_key(profile, config)
            base = f"{url}/v1/default/banks/{quote(bank, safe='')}"
            current = transport("GET", base + "/config", key)
            if current is None:
                state, overrides = "missing", {}
            else:
                if not isinstance(current, dict) or not isinstance(current.get("overrides"), dict):
                    raise ValueError("invalid bank config response")
                state, overrides = "empty", current["overrides"]
            if any(overrides.get(k) for k in MISSION_KEYS):
                same = any(desired.get(k) for k in MISSION_KEYS) and all(not desired.get(k) or overrides.get(k) == desired[k] for k in MISSION_KEYS)
                row.update(state="matching" if same else "kept", action="none")
            else:
                action = "import template" if template else "patch mission" if mission else "none"
                row.update(state=state, action=action)
                if apply and action != "none":
                    if template:
                        transport("POST", base + "/import", key, template)
                    else:
                        if state == "missing":
                            transport("PUT", base, key, {})
                        transport("PATCH", base + "/config", key, {"updates": mission})
        except Exception as exc:
            row.update(state="error", action=str(exc))
        rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", action="append")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--home", default=os.environ.get("HERMES_FLEET_HOME") or os.environ.get("HERMES_HOME") or str(Path.home() / ".hermes"))
    args = parser.parse_args()
    try:
        rows = steer(args.home, args.profile, args.apply)
    except Exception as exc:
        rows = [dict(profile="", bank="", state="error", action=str(exc))]
    if args.json:
        print(json.dumps(rows))
    else:
        print("PROFILE\tBANK\tSTATE\tACTION")
        for row in rows:
            print("\t".join(str(row[k]) for k in ("profile", "bank", "state", "action")))
    return int(any(row["state"] in ("error", "conflict") for row in rows))


if __name__ == "__main__":
    sys.exit(main())
