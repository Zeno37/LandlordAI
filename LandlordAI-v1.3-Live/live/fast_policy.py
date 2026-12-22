"""Score one confirmed floor-20 view with the frozen v0.8 weights.

No VM, save file or training-session access. Slots in results always refer to
the caller's arrays. In particular, symbols in a v0.4 observation are sorted;
their indices are NOT coordinates or a native inventory order.
"""
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import math
import subprocess

BIN = Path(__file__).with_name("fast_policy.exe").resolve()


def _cpu_suffix():
    """"_sse2" when cpu_check.exe reports a CPU without AVX2: then the *_sse2.exe copies run (decision11.cpp
    built for plain x86-64, SSE2: same decisions). Otherwise "": the AVX2 builds, as before."""
    try:
        p = subprocess.run([str(BIN.with_name("cpu_check.exe"))], capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    copies = all(BIN.with_name(n).is_file() for n in ("fast_policy_sse2.exe", "advisor_score_sse2.exe"))
    return "_sse2" if p.returncode == 0 and p.stdout.strip() == "sse2" and copies else ""


CPU_SUFFIX = _cpu_suffix()
BIN = BIN.with_name(f"fast_policy{CPU_SUFFIX}.exe")
PHASES = ("manage", "symbol", "item", "essence")


def _check(condition, message):
    if not condition:
        raise ValueError(message)


class EngineError(ValueError):
    """A decision program could not start, failed or took over 60 s (the advisor window says so)."""


class EngineTimeout(EngineError):
    """A decision program took over 60 s (a slow PC: 02-电脑慢时用这个打开顾问.cmd halves the search)."""


def _run(exe, *args, payload="", what="v1.3 决策失败"):
    """Run one decision program and return its output. argv[0] is the bare file name and live/ the working
    folder: decision11.cpp finds policy_net.bin and ens*.bin next to argv[0], which it reads as an ANSI string,
    so a full path with characters outside the system code page would break it (a relative LBAL11_NET or
    LBAL11_ENS is therefore relative to live/)."""
    try:
        p = subprocess.run([exe.name, *args], executable=str(exe), cwd=str(exe.parent), input=payload, text=True,
                           encoding="utf8", capture_output=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as e:
        raise EngineTimeout(f"{what}：{exe.name} 超过 60 秒没有算完") from e
    except OSError as e:
        raise EngineError(f"{what}：{exe.name} 无法运行（{e}）") from e
    if p.returncode != 0:
        raise EngineError(f"{what}：{exe.name} 退出码 {p.returncode & 0xFFFFFFFF:#x} {p.stderr.strip()}")
    return p.stdout


def _call(*args, payload=""):
    return _run(BIN, *args, payload=payload)


@lru_cache(maxsize=1)
def _catalog():
    weights, limits, ids = _call("--catalog").splitlines()
    symbols, essences = map(int, limits.split())
    return weights.split(), symbols, essences, {name: i for i, name in enumerate(ids.split())}


def _recognized(o):
    _, n, first, ids = _catalog()
    bounds = {"symbol": (1, n), "item": (n, first), "essence": (first, len(ids))}
    lists = {}
    unknown = []
    for key, (lo, hi) in (("items", (n, len(ids))), ("symbols", (1, n)),
                          ("offers", bounds.get(o["phase"], (0, 0)))):
        lists[key] = []
        for i, name in enumerate(o.get(key) or []):
            _check(isinstance(name, str), f"{key} 中的名称无效")
            value = ids.get(name, -1)
            if lo <= value < hi:
                lists[key].append((i, value))
            else:
                unknown.append(dict(field=key, slot=i, name=name))
    pack = o.get("pack") or 0
    if isinstance(pack, str):
        pack = ids.get(pack, -1)
    if type(pack) is not int or not (pack == 0 or n <= pack < len(ids)):
        unknown.append(dict(field="pack", name=o.get("pack")))
        pack = 0
    return lists, pack, unknown


def audit(view):
    """Names absent from the simulator or not supported in their observed role."""
    return _recognized(view["observation"])[2]


def _decide(view, model_path, managing, *, encode_only=False):
    o = view["observation"]
    phase = o["phase"]
    _check(o.get("floor") == 20 and phase in PHASES and managing == (phase == "manage"),
           "需要 20 楼对应阶段的已核实观察")
    offers = o.get("offers") or []
    _check((not offers) if managing else 1 <= len(offers) <= 47, "候选数量不符合决策阶段")
    names = _catalog()[0]
    path = Path(model_path)
    data = path.read_bytes()
    model = json.loads(data)
    _check(model.get("schema") == "lbal-fast-v0.8" and model.get("names") == names,
           "冻结模型格式或参数顺序不符")
    weights = model["best"]
    _check(len(weights) == len(names) and all(type(x) in (float, int) and math.isfinite(x)
           and .1 <= x <= 2.5 for x in weights), "模型参数无效")
    lists, pack, unknown = _recognized(o)
    acts = view.get("legal_actions") or []
    skip = {"type": "skip"} in acts
    roll = {"type": "reroll"} in acts
    # The VM driver cannot consume these packs. Prefer actionable alternatives.
    # Keep native slots intact, even if the only available action is a forced pack.
    if phase=="item" and not o.get("use_packs"):
        packs={"lunchbox","adoption_papers","symbol_bomb_big","symbol_bomb_small","symbol_bomb_very_big","barrel_o_dwarves","booster_pack","symbol_bomb_quantum","blue_suits","red_suits","goldilocks"}
        auto=[(i,x) for i,x in lists["offers"] if offers[i] not in packs]
        if auto or skip:
            lists["offers"]=auto
    if not managing:
        for i, name in enumerate(offers):
            _check(dict(type="take", slot=i, name=name) in acts, "原版候选与可选动作不一致")
    def number(key, fallback=None):
        x = o.get(key)
        x = fallback if x is None else x
        _check(type(x) is int, f"缺少有效的观察字段 {key}")
        return x

    post = o.get("post", False)
    _check(type(post) is bool and type(view["turn"]) is int, "转数或交租状态无效")
    fields = [PHASES.index(phase), view["turn"], number("paid", 0), number("coins"),
              number("rent_amount"), number("spins_left"), number("reroll_tokens", 0),
              number("reroll_cost", 1), number("removal_tokens", 0), number("removal_cost", 1),
              number("essence_tokens", 0), number("hp", 1500), int(post), number("redraw", 0),
              pack, int(skip), int(roll)]
    recent = (o.get("recent_gross") or [])[-8:]
    _check(all(type(x) is int for x in recent), "最近收入记录无效")
    fields.extend([len(recent), *recent, len(lists["symbols"])])
    states=o.get('instances') or [[0,0,0] for k in o['symbols']]
    _check(len(states)==len(o['symbols']),'逐符号状态数量不一致')
    for i,x in lists["symbols"]:
        fields.extend([x,*states[i]])
    blocked_names=set(o.get('blocked_removals',[]))
    blocked_ids=[x for i,x in lists["symbols"] if o["symbols"][i] in blocked_names]
    fields.extend([len(blocked_ids),*blocked_ids])
    disabled = o.get("disabled_slots")
    touched = set(o.get("touched_slots") or [])
    fields.append(len(lists["items"]))
    for i, x in lists["items"]:
        # Unconfirmed switches cannot be operated. Avoid crediting an
        # unverified item effect when the native save omits switch state.
        active = disabled is not None and i not in disabled
        # Only independently verifiable switch slots are offered. Other switches
        # must not win the ranking over a verifiable cash-out.
        blocked = i not in o.get("switch_slots",[]) or disabled is None or i in touched or o["items"].count(o["items"][i]) > 1
        fields.extend([x, int(active), int(blocked)])
    fields.append(len(lists["offers"]))
    fields.extend(x for _, x in lists["offers"])

    def record(action):
        if unknown:
            event = dict(run_id=view.get("run_id"), turn=view["turn"], phase=phase, unknown=unknown,
                         offers=offers, action=action, model_sha256=hashlib.sha256(data).hexdigest())
            with (path.parent / "policy_unknown.jsonl").open("a", encoding="utf8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
        return action

    if not managing and not lists["offers"] and not (skip or (phase == "symbol" and roll)):
        record(None)
        raise ValueError("无可识别的合法候选，禁止替选 " + str(offers))
    payload=" ".join(map(str, [*weights, *fields])) + "\n"
    if encode_only:
        return payload, lists, unknown
    op, raw_slot = _call(payload=payload).split()
    action = {"type": op}
    if op in ("take", "remove", "enable", "disable"):
        key = {"take": "offers", "remove": "symbols"}.get(op, "items")
        index = int(raw_slot)
        _check(0 <= index < len(lists[key]), "策略返回的位置越界")
        slot = lists[key][index][0]
        action.update(slot=slot, name=o[key][slot])
    if not managing:
        _check(action in acts, "所选动作未经原版界面确认")
        return record(acts[acts.index(action)])
    if acts and any(a["type"] in ("pass", "remove", "enable", "disable") for a in acts):
        if action not in acts:
            action = {"type": "pass"}
    return record(action)


def choose(view, model_path):
    """Return an exact action from view['legal_actions']."""
    return _decide(view, model_path, False)


def manage(view, model_path):
    """Recommend an inventory operation. The caller must verify its UI target."""
    return _decide(view, model_path, True)


def explain(view, model_path):
    """Same C++ policy, with the ranking and rent forecast exposed for review."""
    managing = view["observation"]["phase"] == "manage"
    payload, lists, unknown = _decide(view, model_path, managing, encode_only=True)
    result = json.loads(_run(BIN.with_name(f"advisor_score{CPU_SUFFIX}.exe"), payload=payload,
                             what="v1.3 期望计算失败"))
    for a in [result["recommended"], *result["scores"]]:
        op = a["type"]
        if op in ("take", "remove", "enable", "disable"):
            key = {"take":"offers", "remove":"symbols"}.get(op, "items")
            _check(0 <= a["slot"] < len(lists[key]), "候选位置越界")
            a["slot"] = lists[key][a["slot"]][0]
            _check(a["name"] == view["observation"][key][a["slot"]], "候选名称不符")
    if unknown:
        result["unknown"] = unknown
        result["context"].pop("forecast", None)
    return result
