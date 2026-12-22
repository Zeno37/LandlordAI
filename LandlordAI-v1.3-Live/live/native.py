"""只读解析原版 v1.2.24 的 run_logs。输入为日志内容，绝不访问主机存档。

parse(raw) 返回最后一次明确结算和结算后的事件。symbols 只含棋盘上能观察到
的非空格，不能当作完整背包。coins 与 items 同样只表示结算当时的状态。
parse(raw, history=True) 附带逐转记录。截断的尾片段可查看事件，不能证明
局号或已转数。使用 native_end 判断结局时必须同时检查 ok 和 run_id。

verify(before, after, view, action) 对照实际发送指令前后的完整快照与已经
在屏幕上确认的有序候选。verified 只说明这一指令有唯一的对应日志事件，
不能凭它证明候选来源、楼层、输入是否由 AI 执行或其他指令是否成功。
"""

import json
import re
from collections import deque

START = re.compile(r"--- STARTING RUN #(\d+) ---")
RESUME = re.compile(r"--- CONTINUING RUN #(\d+) ---")
VERSION = re.compile(r"--- v([0-9]+(?:\.[0-9]+)+) ---")
SPIN = re.compile(r"--- SPIN #(\d+) ---")
GAIN = re.compile(r"Gained (-?\d+) (coins|reroll tokens|removal tokens|essence tokens) this spin")
BALANCE = re.compile(r"Coin total is now (-?\d+) after spinning")
ITEMS = re.compile(r"There are (\d+) items:")
ID = re.compile(r"[a-z0-9_]+")
CELL = re.compile(r"([a-z0-9_]+)(?:\s*\([^()]*\))?")
STAMP = re.compile(r"\[[0-9][^\]\r\n]{1,80}\]")
END = ("VICTORY", "GAME OVER")
AUTOMATIC = {"empty", "dud", "hex_of_destruction", "lucky_seven"}
AUTOMATIC_EVENTS = {"Added symbols: [dud]", "Added symbols: [hex_of_destruction]",
                    "Added item: lucky_seven"}


def _text(raw):
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8-sig", errors="replace")
    if not isinstance(raw, str):
        raise TypeError("日志须为文本或字节。")
    return raw.removeprefix("\ufeff").replace("\r\n", "\n")


def _body(line):
    stamp, sep, content = line.partition("] ")
    if not sep or not STAMP.fullmatch(stamp + "]") or "\ufffd" in content:
        return None
    return content.strip() or None


def _cells(text):
    """括号内可能还有逗号，保留 ID、顺序及重复项。"""
    if not text.startswith("[") or not text.endswith("]"):
        return None
    result = []
    i = 1
    while i < len(text)-1:
        match = CELL.match(text, i)
        if not match:
            return None
        result.append(match[1])
        i = match.end()
        if i < len(text)-1:
            if not text.startswith(", ", i) or i + 2 >= len(text)-1:
                return None
            i += 2
    return result


def _last_layout(block):
    # A missing layout must not erase an actual settlement or imply zero inventory.
    board = items = None
    for j, line in enumerate(block):
        if line == "Spin layout after effects is:":
            rows = [_cells(x) for x in block[j+1:j+5]]
            board = (sum(rows, []) if len(rows)==4 and
                     all(x is not None and len(x)==5 for x in rows) else None)
        elif (m := ITEMS.fullmatch(line)) and j+1 < len(block):
            items = _cells(block[j+1])
            if items is not None and len(items) != int(m[1]):
                items = None
    return board, items


def parse(raw, *, history=False):
    """Return the latest observation. Never infer a floor, future offers or a loss."""
    text = _text(raw)
    partial = bool(text and not text.endswith("\n"))
    if partial:
        # A write in progress might still extend the apparent last line.
        text = text.rpartition("\n")[0]
    lines = text.splitlines()
    start = START.fullmatch(_body(lines[0]) or "") if lines else None
    rid = int(start[1]) if start else None
    version = None
    issues = []
    if rid is None:
        issues.append("no_run_header")
    if partial:
        issues.append("partial_line")
    end = None
    spin = last_spin = None
    duplicate = count = resumes = 0
    recent = deque(maxlen=8)
    last = None
    block = []
    turns = []
    gross = None
    tokens = {}
    for i, line in enumerate(lines):
        if not line:
            continue
        s = _body(line)
        if s is None:
            if i or rid is not None:
                issues.append("bad_log_line")
            continue
        if i == 0 and start:
            continue
        if s.startswith("Effect - "):
            continue
        if s.startswith("---"):
            if (m := VERSION.fullmatch(s)):
                if version and version != m[1]:
                    issues.append("version_changed")
                version = m[1]
            elif (m := SPIN.fullmatch(s)):
                if spin is not None and (last is None or last["spin"] != spin):
                    issues.append("incomplete_spin")
                spin = int(m[1])
                if last_spin is None:
                    if rid is not None and spin != 0:
                        issues.append("missing_initial_spin")
                elif spin <= last_spin:
                    issues.append("spin_order")
                elif spin != last_spin + 1:
                    recent.clear()
                    if spin != last_spin + 2 or not last or not last["duplicate"]:
                        issues.append("missing_spin")
                last_spin = spin
                gross, tokens, block = None, {}, []
                continue
            elif (m := RESUME.fullmatch(s)):
                resumes += 1
                if int(m[1]) != rid:
                    issues.append("run_changed")
            else:
                issues.append("unknown_header")
        if s in END:
            end = s
            if last is None or last["spin"] != spin:
                issues.append("unsettled_end")
            break  # Exclude subsequent endless play.
        if spin is None:
            continue
        if s.startswith("Gained ") and (m := GAIN.fullmatch(s)):
            if m[2] == "coins":
                if gross is not None and gross != int(m[1]):
                    issues.append("gross_changed")
                gross = int(m[1])
            else:
                tokens[m[2].split()[0]] = int(m[1])
        if s.startswith("Coin total is now ") and (m := BALANCE.fullmatch(s)):
            coins = int(m[1])
            if gross is None:
                issues.append("no_gross")
                recent.clear()
            if last is not None and last["spin"] == spin:
                if last["coins"] != coins or last["gross"] != gross:
                    issues.append("settlement_changed")
                duplicate += 1
                last["events"] = []
                last["duplicate"] = True
            else:
                count += 1
                if gross is not None:
                    recent.append(gross)
                last = dict(spin=spin, gross=gross, coins=coins, events=[],
                            duplicate=False, tokens_gained=tokens.copy())
                if history:
                    turns.append(last)
            if history:
                last["board"], last["items"] = _last_layout(block)
            continue
        if last is not None and last["spin"] == spin:
            last["events"].append(s)
        block.append(s)
    if version != "1.2.24":
        issues.append("unverified_version")
    settled = last is not None and last["spin"] == spin
    board, items = _last_layout(block) if settled else (None, None)
    result = dict(
        ok=not issues, issues=list(dict.fromkeys(issues)), partial=partial,
        version=version, run_id=rid, turn=count if rid is not None else None,
        spin=spin, settled=settled, native_end=end, recent_gross=list(recent),
        gross=last["gross"] if settled else None, coins=last["coins"] if settled else None,
        tokens_gained=last["tokens_gained"] if settled else {},
        board=board, symbols=None if board is None else [x for x in board if x!="empty"],
        items=items, events=last["events"].copy() if settled else [],
        duplicate=bool(settled and last["duplicate"]), duplicates=duplicate, resumes=resumes,
    )
    if history:
        result["turns"] = turns
    return result


def tail(before, after):
    """Return newly appended message bodies. Unknown offsets are not an empty delta.

    For rotating tails, require the same full timestamped spin header and settlement
    inside the overlap. Only use full snapshots to verify a training action.
    """
    a, b = _text(before), _text(after)
    if not a or not b or not a.endswith("\n") or not b.endswith("\n"):
        return None
    if b.startswith(a):
        delta = b[len(a):]
    else:
        anchor = a.rfind("] --- SPIN #")
        if anchor < 0:
            return None
        shared = a[a.rfind("\n", 0, anchor)+1:]
        if "] Coin total is now " not in shared or b.count(shared) != 1:
            return None
        pre, _, delta = b.partition(shared)
        if pre and not pre.endswith("\n"):
            return None
        if any("] --- STARTING RUN #" in s or "] --- CONTINUING RUN #" in s
               for s in pre.splitlines()):
            return None
    added = [_body(x) for x in delta.splitlines()]
    if any(s is None or START.fullmatch(s) or RESUME.fullmatch(s) for s in added):
        return None
    return added


def _expected(view, action):
    o = view.get("observation", {})
    if not isinstance(o, dict):
        return None, "missing_observation"
    phase = o.get("phase")
    offers = o.get("offers")
    actions = view.get("legal_actions")
    if phase not in ("symbol", "item", "essence"):
        return None, "not_a_selection"
    if not isinstance(offers, list) or not offers or not all(
            isinstance(x, str) and ID.fullmatch(x) for x in offers):
        return None, "missing_visible_offers"
    if not isinstance(actions, list) or action not in actions or not all(
            isinstance(x, dict) for x in actions):
        return None, "not_legal"
    takes = [x for x in actions if x.get("type") == "take"]
    if len(takes) != len(offers) or any(
            type(x.get("slot")) is not int or x["slot"] != i or x.get("name") != offers[i]
            for i, x in enumerate(takes)):
        return None, "inconsistent_offers"
    if action.get("type") == "skip":
        return "Skipped symbols" if phase == "symbol" else "Skipped items", None
    if action.get("type") != "take":
        return None, "no_direct_log_evidence"
    name = action.get("name")
    if name in AUTOMATIC:
        return None, "possible_automatic_effect"
    if offers.count(name) != 1:
        return None, "ambiguous_slot"
    if (phase == "essence") != name.endswith("_essence"):
        return None, "phase_mismatch"
    return (f"Added symbols: [{name}]" if phase == "symbol" else f"Added item: {name}"), None


def verify(before, after, view, action, *, allow_automatic=False):
    """核对一次已执行的选择或跳过，不从历史日志反推出候选。

    默认只接受一条对应消息。选择 allow_automatic 时，唯一匹配事件之外
    只允许明确列出的自动附带消息。自动消息不算作模型操作。
    """
    def fail(reason, event=None):
        return dict(verified=False, reason=reason, event=event)

    if not isinstance(view, dict) or not isinstance(action, dict):
        return fail("invalid_input")
    expected, reason = _expected(view, action)
    if not expected:
        return fail(reason)
    a, b = _text(before), _text(after)
    if not b.startswith(a):
        return fail("incomplete_snapshot")
    added = tail(a, b)
    if added is None:
        return fail("not_append_only")
    if not added:
        return fail("no_change")
    state = parse(a)
    if not state["ok"] or not state["settled"] or state["native_end"]:
        return fail("not_a_live_settlement")
    if state["duplicate"] or any(RESUME.fullmatch(x) for x in state["events"]):
        return fail("ambiguous_settlement")
    if (type(view.get("run_id")) is not int or type(view.get("turn")) is not int or
            state["run_id"] != view["run_id"] or state["turn"] != view["turn"]):
        return fail("different_run_or_turn")
    if len(added) == 1 and added[0] != expected:
        return fail("event_mismatch", added[0])
    if added.count(expected) != 1:
        return fail("not_a_single_event")
    other = [s for s in added if s != expected]
    if other:
        if not allow_automatic or any(s not in AUTOMATIC_EVENTS for s in other):
            return fail("not_a_single_event")
        return dict(verified=True, reason="matching_event_with_automatic",
                    event=expected, automatic=other)
    return dict(verified=True, reason="single_matching_event", event=expected)


def _ids(values):
    if not isinstance(values, list):
        return None
    result = []
    for entry in values:
        name = entry.get("type") if isinstance(entry, dict) else entry
        if not isinstance(name, str) or not ID.fullmatch(name):
            return None
        result.append(name)
    return result


def _off_slots(items, entries):
    if items == []:
        return []
    if not items or not isinstance(entries, list) or len(entries) != len(items):
        return None
    disabled = []
    for i, (name, entry) in enumerate(zip(items, entries)):
        if not isinstance(entry, dict) or entry.get("type") != name:
            return None
        if type(entry.get("disabled")) is not bool:
            return None
        if entry["disabled"]:
            disabled.append(i)
    return disabled


def read_save(save):
    """白名单提取 LBAL.save，不读取待抽序列、隐藏事件队列或未来奖励。

    ok 表示存档内局号、楼层与转号可读。请核对实机画面、日志文件名及
    run_id，存档可能滞后。save_spin 不直接等同于 parse(log)["turn"]。
    symbols 只汇总当前卷轴的非空符号，按名称排序，不可据此点击背包。
    offers 保留存档顺序和重复项。未知格式返回 None，明确空列表返回 []。
    """
    fields = ("run_id run_timestamp floor save_spin coins rent_amount spins_left "
              "reroll_cost reroll_tokens removal_cost removal_tokens essence_tokens "
              "times_rent_paid times_to_pay_rent doing_boss_fight endless_mode modded_run "
              "offers items symbols disabled_slots disabled_items symbols_to_choose_from "
              "items_to_choose_from spinning").split()
    result = dict.fromkeys(fields)
    result.update(ok=False, issues=[])
    if not isinstance(save, (str, bytes)) or not save:
        result["issues"].append("no_save")
        return result
    popup_path = "/root/Main/Pop-up Sprite/Pop-up"
    items_path = "/root/Main/Items"
    coins_path = "/root/Main/Coins"
    reel_paths = ["/root/Main/Reels/Reel" + k for k in ("","2","3","4","5")]
    wanted = {popup_path, items_path, coins_path, *reel_paths}
    objects = {}
    for row in _text(save).splitlines():
        if not row.strip():
            continue
        try:
            obj = json.loads(row)
        except ValueError:
            result["issues"].append("incomplete_save")
            return result
        if not isinstance(obj, dict) or not isinstance(obj.get("path"), str):
            result["issues"].append("bad_save_object")
            return result
        path = obj["path"]
        if path in wanted:
            if path in objects:
                result["issues"].append("duplicate_object")
                return result
            objects[path] = obj
    pop = objects.get(popup_path, {})
    for key, original in (("run_id","total_runs"),("floor","current_floor"),
                          ("save_spin","spins"),("run_timestamp","run_timestamp")):
        value = pop.get(original)
        if type(value) is int and value >= (1 if key=="floor" else 0):
            result[key] = value
        elif key != "run_timestamp":
            result["issues"].append("missing_" + key)
    for key in ("reroll_cost", "reroll_tokens", "removal_cost", "removal_tokens",
                "essence_tokens", "times_rent_paid", "times_to_pay_rent",
                "symbols_to_choose_from", "items_to_choose_from"):
        value = pop.get(key)
        if type(value) is int and value >= 0:
            result[key] = value
    for key in ("doing_boss_fight", "endless_mode", "modded_run"):
        if type(pop.get(key)) is bool:
            result[key] = pop[key]
    rent = pop.get("rent_values")
    if isinstance(rent, list) and len(rent)==2 and all(type(n) is int and n>=0 for n in rent):
        result["rent_amount"], result["spins_left"] = rent
    coins = objects.get(coins_path, {}).get("coins")
    if type(coins) is int:
        result["coins"] = coins
    result["offers"] = _ids(pop.get("saved_card_types"))
    source = objects.get(items_path, {})
    items = result["items"] = _ids(source.get("item_types"))
    slots = _off_slots(items, source.get("saved_item_data"))
    if slots is None:
        slots = _off_slots(items, source.get("item_types"))
    if slots is not None:
        result["disabled_slots"] = slots
        result["disabled_items"] = [items[i] for i in slots]
    reels = [objects.get(path,{}) for path in reel_paths]
    if all(type(r.get("spinning")) is bool for r in reels):
        result["spinning"] = any(r["spinning"] for r in reels)
    if result["spinning"] is not True:
        rows = [_ids(r.get("icon_types")) for r in reels]
        if all(row is not None for row in rows):
            result["symbols"] = sorted(x for row in rows for x in row if x != "empty")
    result["ok"] = not result["issues"]
    return result
