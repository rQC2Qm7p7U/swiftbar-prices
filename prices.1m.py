#!/usr/bin/env python3
# <xbar.title>Prices: QQQI, BTC and more</xbar.title>
# <xbar.version>v1.0.2</xbar.version>
# <xbar.desc>Stock, ETF and crypto prices in the menu bar: portfolio, P/L, dividends, alerts and settings</xbar.desc>
# <xbar.dependencies>python3, curl</xbar.dependencies>
# <swiftbar.hideAbout>true</swiftbar.hideAbout>
# <swiftbar.hideRunInTerminal>true</swiftbar.hideRunInTerminal>
# <swiftbar.hideLastUpdated>true</swiftbar.hideLastUpdated>
# <swiftbar.hideDisablePlugin>true</swiftbar.hideDisablePlugin>
# <swiftbar.hideSwiftBar>true</swiftbar.hideSwiftBar>

"""SwiftBar plugin: prices in the macOS menu bar. See README.md for details."""

import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime

__version__ = "1.0.2"

HOME = os.path.expanduser("~")
CONF = os.path.join(HOME, ".config", "swiftbar_prices.json")
CACHE = os.path.join(HOME, ".cache", "swiftbar_prices.json")
SCRIPT = os.path.abspath(__file__)
HOSTS = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]
UA = "Mozilla/5.0"  # Yahoo rejects long browser-like User-Agent strings with HTTP 429
GREEN, RED, GRAY = "#30B94D", "#E5484D", "#8E8E93"

HIST_EVERY = 6 * 3600      # how often to refresh the yearly data and dividends
FAIL_BACKOFF = 300         # pause after a failed price request
HIST_BACKOFF = 3600        # pause after a failed history request
NET_CODES = {6, 7, 28, 35, 52, 56}   # curl exit codes meaning "no network" / timeout

DEFAULT_CONF = {
    "tickers": [
        {"sym": "QQQI", "icon": "Ⓠ", "qty": 0, "cost": 0, "bar": True, "interval": None, "alerts": []},
        {"sym": "BTC-USD", "icon": "₿", "qty": 0, "cost": 0, "bar": True, "interval": None, "alerts": []},
    ],
    "lang": "auto",       # "auto" (system language), "en" or "ru"
    "bar_style": "dot",   # up/down indicator: "dot" (🟢 Ⓠ), "replace" (🟢 instead of the icon), "off"
    "show_total": True,   # total portfolio value in the bar
    "alerts": True,       # notifications for big daily moves
    "alert_pct": 5.0,     # daily-move threshold, %
    "div_alerts": True,   # notifications for new dividends
    "sound": "Glass",     # notification sound (None = silent)
}
INTERVALS = [60, 300, 900, 3600, 14400]
SOUNDS = ["Glass", "Ping", "Hero", "Funk", "Submarine", "Sosumi", "Basso", "Blow", "Bottle",
          "Frog", "Morse", "Pop", "Purr", "Tink"]
CUR = {"USD": "$", "EUR": "€", "GBP": "£"}

# ---------- localization ----------
# English strings are the keys; Russian translations are looked up when the language is "ru".
RU = {
    "Prices": "Курсы", "Cancel": "Отмена", "OK": "OK", "Remove": "Удалить",
    "no network": "нет сети", "timeout": "таймаут",
    "Yahoo rejected the request (rate limit?), retrying in 5 min":
        "Yahoo отклонил запрос (возможен лимит), повтор через 5 мин",
    "curl error {code}": "curl, код {code}", "data error ({kind})": "ошибка данных ({kind})",
    "1 min": "1 мин", "5 min": "5 мин", "15 min": "15 мин", "1 hour": "1 час", "4 hours": "4 часа",
    "Market open": "Рынок открыт", "Pre-market": "Премаркет", "Post-market": "Постмаркет",
    "Market closed": "Рынок закрыт", "Trades 24/7": "Торги 24/7",
    "Jan": "янв", "Feb": "фев", "Mar": "мар", "Apr": "апр", "May": "мая", "Jun": "июн",
    "Jul": "июл", "Aug": "авг", "Sep": "сен", "Oct": "окт", "Nov": "ноя", "Dec": "дек",
    "week": "неделя", "month": "месяц", "year": "год",
    # menu
    "⚠︎ no network": "⚠︎ нет сети",
    "{icon} {sym}: no data": "{icon} {sym}: нет данных",
    "↳ Position: {qty} × {price} = {value}  ({day} today)": "↳ Позиция: {qty} × {price} = {value}  ({day} за день)",
    "↳ P/L: {pl} vs. average {cost}": "↳ Прибыль: {pl} от средней {cost}",
    "↳ From 52-week high: {pct} (high {hi})": "↳ От максимума за год: {pct} (макс. {hi})",
    "↳ Dividend: {amt} (ex-date {date})": "↳ Дивиденд: {amt} (экс-дата {date})",
    "  ·  next ≈ {date}": "  ·  след. ≈ {date}",
    "↳ Last 12 months: {total} per share, yield {y}": "↳ За 12 мес.: {total} на шт., доходность {y}",
    "  ·  ≈ {inc}/year on your position": "  ·  ≈ {inc}/год на вашу позицию",
    "↳ {label}: {price} ({ch} vs. close)": "↳ {label}: {price} ({ch} к закрытию)",
    "updated {time}, every {every}": "обновлено {time}, раз в {every}",
    " · error: {err}": " · ошибка: {err}",
    "Σ Total: {total}   {day} ({pct}) today": "Σ Всего: {total}   {day} ({pct}) за день",
    "Σ P/L: {pl} ({pct}) on positions with a buy price": "Σ Прибыль: {pl} ({pct}) по позициям с ценой покупки",
    # settings menu
    "⚙︎ Settings": "⚙︎ Настройки",
    "Up/down indicator in the bar": "Индикатор роста/падения в баре",
    "🟢 Ⓠ 49.0 — dot before the icon": "🟢 Ⓠ 49.0 — точка перед значком",
    "🟢 49.0 — dot instead of the icon": "🟢 49.0 — точка вместо значка",
    "Ⓠ 49.0 — no indicator": "Ⓠ 49.0 — без индикатора",
    "Show total value in the bar": "Показывать общую сумму в баре",
    "Notifications for big daily moves": "Уведомления о сильном движении",
    "Notification threshold: {pct}% …": "Порог уведомлений: {pct}% …",
    "Notifications for new dividends": "Уведомления о новых дивидендах",
    "Notification sound": "Звук уведомлений", "No sound": "Без звука",
    "Language": "Язык", "Auto (system)": "Авто (как в системе)",
    "Quantity: {v} …": "Количество: {v} …", "not set": "не задано",
    "Average buy price: {v} …": "Средняя цена покупки: {v} …",
    "Average buy price: not set …": "Средняя цена покупки: не задана …",
    "Icon: {icon} …": "Значок: {icon} …", "Show in the bar": "Показывать в баре",
    "Price alerts": "Уведомления по цене", "Remove level {price}": "Удалить уровень {price}",
    "Add level …": "Добавить уровень …", "Refresh interval": "Обновлять",
    "Auto (crypto — 1 min, stocks/ETFs — 1 hour)": "Авто (крипто — 1 мин, акции/ETF — 1 час)",
    "Every {name}": "Раз в {name}", "Remove from list": "Удалить из списка",
    "Add ticker …": "Добавить тикер …", "Refresh now": "Обновить сейчас",
    # notifications
    "Price {price} (threshold {th}%)": "Цена {price} (порог {th}%)",
    "{icon} {sym} reached {price}": "{icon} {sym} достиг {price}", "Now {price}": "Сейчас {price}",
    "{icon} {sym}: new dividend": "{icon} {sym}: новый дивиденд",
    "{amt} per share{extra}": "{amt} на 1 шт.{extra}",
    " · ≈ {v} on your position": " · ≈ {v} на вашу позицию",
    # dialogs
    "Daily-move notification threshold, %": "Порог дневного изменения для уведомлений, %",
    "A number is required, e.g. 5": "Нужно число, например 5",
    "How many {sym} do you hold? (empty or 0 = exclude from total)":
        "Сколько {sym} у вас? (пусто или 0 — не учитывать в сумме)",
    "A number is required, e.g. 0.25": "Нужно число, например 0.25",
    "Average buy price of {sym}, $ (empty = no P/L)": "Средняя цена покупки {sym}, $ (пусто — не считать прибыль)",
    "A number is required, e.g. 48.5": "Нужно число, например 48.5",
    "Icon for {sym} (a symbol or short text)": "Значок для {sym} (символ или короткий текст)",
    "Notify when {sym} reaches a price.\n{now}Enter the full price, e.g. 40000 — you will be notified "
    "when the price reaches it (from above or below).":
        "Уведомление при достижении цены {sym}.\n{now}Введите полную цену, например 40000 — оповещение придёт, "
        "когда цена дойдёт до неё (сверху или снизу).",
    "Now: {price}\n": "Сейчас: {price}\n",
    "A full number is required, e.g. 40000": "Нужно полное число, например 40000",
    "Remove {sym} from the list?": "Удалить {sym} из списка?",
    "Yahoo Finance ticker (e.g. ETH-USD, SPY, AAPL, ^GSPC)": "Тикер Yahoo Finance (например ETH-USD, SPY, AAPL, ^GSPC)",
    "Invalid ticker. Letters, digits and . - = ^ are allowed": "Недопустимый тикер. Разрешены буквы, цифры и . - = ^",
    "{sym} is already in the list": "{sym} уже в списке",
    "Could not fetch data for “{sym}”. Check the ticker on finance.yahoo.com":
        "Не удалось получить данные для «{sym}». Проверьте тикер на finance.yahoo.com",
}
_LANG = "en"
_SYSTEM_LANG = None


def system_lang():
    """'ru' if the first macOS preferred language is Russian, else 'en'."""
    global _SYSTEM_LANG
    if _SYSTEM_LANG is None:
        _SYSTEM_LANG = "en"
        try:
            out = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleLanguages"],
                                 capture_output=True, text=True, timeout=3).stdout
            m = re.search(r'\(\s*"?([A-Za-z]{2,3})', out)
            if m and m.group(1).lower() == "ru":
                _SYSTEM_LANG = "ru"
        except Exception:  # noqa: S110 - language detection is best-effort
            pass
    return _SYSTEM_LANG


def set_lang(conf):
    global _LANG
    choice = conf.get("lang", "auto")
    _LANG = choice if choice in ("en", "ru") else system_lang()


def tr(text, **kw):
    if _LANG == "ru":
        text = RU.get(text, text)
    return text.format(**kw) if kw else text


# ---------- sanitizing ----------
SYMBOL_RE = re.compile(r"^[A-Z0-9.\-=^]{1,20}$")


def clean_text(s, limit=12):
    """Strip characters that could break or inject into SwiftBar menu lines."""
    s = "".join(ch for ch in str(s) if ch.isprintable() and ch not in '|"\'\\')
    return s.strip()[:limit]


def clean_currency(c):
    return c if isinstance(c, str) and re.fullmatch(r"[A-Z]{3}", c) else "USD"


# ---------- storage ----------
def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # portfolio data: owner-only
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:  # noqa: S110 - saving is best-effort; the next run retries
        pass


def load_conf():
    conf = load_json(CONF, None)
    if not isinstance(conf, dict) or not conf.get("tickers"):
        conf = json.loads(json.dumps(DEFAULT_CONF))
        save_json(CONF, conf)
    if "bar_style" not in conf:  # migrate the old boolean "bar_color" setting
        conf["bar_style"] = "dot" if conf.get("bar_color", True) else "off"
    for k, v in DEFAULT_CONF.items():
        conf.setdefault(k, v)
    conf["tickers"] = [t for t in conf["tickers"]
                       if isinstance(t, dict) and SYMBOL_RE.match(str(t.get("sym", "")))]
    for t in conf["tickers"]:
        t.setdefault("cost", 0)
        t.setdefault("alerts", [])
        t["icon"] = clean_text(t.get("icon") or t["sym"]) or t["sym"]
    set_lang(conf)
    return conf


# ---------- data ----------
class FetchError(Exception):
    def __init__(self, msg, net=False):
        super().__init__(msg)
        self.net = net


def data_error(e):
    return FetchError(tr("data error ({kind})", kind=e.__class__.__name__))


def get_chart(symbol, params):
    last = None
    q = urllib.parse.quote(symbol)
    for host in HOSTS:
        url = f"https://{host}/v8/finance/chart/{q}?{params}"
        try:
            out = subprocess.run(
                ["/usr/bin/curl", "-s", "-f", "-m", "10", "--proto", "=https",
                 "--max-filesize", "5000000", "-A", UA, url],
                capture_output=True, text=True, timeout=15, check=True,
            ).stdout
            return json.loads(out)["chart"]["result"][0]
        except subprocess.CalledProcessError as e:
            if e.returncode in NET_CODES:
                last = FetchError(tr("no network"), True)
            elif e.returncode == 22:
                last = FetchError(tr("Yahoo rejected the request (rate limit?), retrying in 5 min"))
            else:
                last = FetchError(tr("curl error {code}", code=e.returncode))
        except subprocess.TimeoutExpired:
            last = FetchError(tr("timeout"), True)
        except Exception as e:
            last = data_error(e)
    raise last


def fetch(symbol):
    res = get_chart(symbol, "range=1d&interval=5m&includePrePost=true")
    try:
        meta = res["meta"]
        price = meta["regularMarketPrice"]
        prev = meta.get("chartPreviousClose") or meta.get("previousClose") or price
        kind = "crypto" if meta.get("instrumentType") == "CRYPTOCURRENCY" else "stock"
        now = time.time()
        state, ext = "24/7", None
        if kind == "stock":
            state = "closed"
            for key, name in (("pre", "pre"), ("regular", "open"), ("post", "post")):
                per = (meta.get("currentTradingPeriod") or {}).get(key)
                if per and per["start"] <= now < per["end"]:
                    state = name
            if state in ("pre", "post"):
                closes = [x for x in res["indicators"]["quote"][0].get("close", []) if x is not None]
                ext = closes[-1] if closes else None
        return {
            "price": price, "prev": prev, "pct": (price - prev) / prev * 100 if prev else 0.0,
            "kind": kind, "state": state, "ext": ext,
            "cur": clean_currency(meta.get("currency")), "ts": now,
        }
    except Exception as e:
        raise data_error(e) from e


def fetch_hist(symbol):
    """One year of daily data: week/month/year change, 52-week high and dividends."""
    res = get_chart(symbol, "range=1y&interval=1d&events=div")
    try:
        now = time.time()
        stamps = res.get("timestamp") or []
        q = res["indicators"]["quote"][0]
        closes, highs = q.get("close") or [], q.get("high") or []
        pairs = [(t, c) for t, c in zip(stamps, closes) if c is not None]

        def ref(days, min_age=None):
            cand = [c for t, c in pairs if t <= now - days * 86400]
            if cand:
                return cand[-1]
            if min_age and pairs and pairs[0][0] <= now - min_age * 86400:
                return pairs[0][1]
            return None

        raw_divs = (res.get("events", {}).get("dividends", {}) or {}).values()
        divs = sorted([d["date"], d["amount"]] for d in raw_divs)
        return {
            "w": ref(7), "m": ref(30), "y": ref(365, 340),
            "hi": max([h for h in highs if h is not None] or [0]) or None,
            "divs": divs, "ts": now,
        }
    except Exception as e:
        raise data_error(e) from e


def default_interval(kind):
    return 60 if kind == "crypto" else 3600


def effective_interval(t, entry):
    return t.get("interval") or default_interval((entry or {}).get("kind", "stock"))


# ---------- formatting ----------
def cs(cur):
    return CUR.get(cur, cur + " ")


def fmt_bar_price(p):
    if p >= 10000:
        return f"{p / 1000:.1f}"
    if p >= 1000:
        return f"{p:,.0f}"
    return f"{p:,.4f}" if p < 1 else f"{p:,.1f}"


def fmt_price(p, cur="USD"):
    return f"{cs(cur)}{p:,.4f}" if p < 1 else f"{cs(cur)}{p:,.2f}"


def fmt_compact(v):
    if v >= 1e6:
        return f"${v / 1e6:.2f}M"
    if v >= 1000:
        return f"${v / 1000:.1f}k"
    return f"${v:,.0f}"


def fmt_signed(v, cur="USD"):
    return f"{'+' if v >= 0 else '−'}{cs(cur)}{abs(v):,.2f}"


def fmt_pct(p):
    return f"{'+' if p >= 0 else '−'}{abs(p):.1f}%"


def fmt_qty(q):
    return f"{q:g}"


def fmt_date(ts):
    d = datetime.fromtimestamp(ts)
    month = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.month - 1]
    return f"{d.day} {tr(month)}"


def interval_name(secs):
    names = {60: "1 min", 300: "5 min", 900: "15 min", 3600: "1 hour", 14400: "4 hours"}
    return tr(names[secs]) if secs in names else f"{secs} s"


STATE_LABEL = {"open": "Market open", "pre": "Pre-market", "post": "Post-market",
               "closed": "Market closed", "24/7": "Trades 24/7"}


# ---------- actions invoked from the menu ----------
def esc(s):
    """Escape a value for use inside an AppleScript string literal."""
    return str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def ask(prompt, default=""):
    script = (f'text returned of (display dialog "{esc(prompt)}" default answer "{esc(default)}" '
              f'with title "{esc(tr("Prices"))}" buttons {{"{esc(tr("Cancel"))}", "OK"}} default button "OK")')
    r = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def confirm(prompt, ok_label):
    cancel = tr("Cancel")
    script = (f'display dialog "{esc(prompt)}" with title "{esc(tr("Prices"))}" '
              f'buttons {{"{esc(cancel)}", "{esc(ok_label)}"}} default button "{esc(cancel)}"')
    return subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True).returncode == 0


def message(text):
    subprocess.run(["/usr/bin/osascript", "-e",
                    f'display dialog "{esc(text)}" with title "{esc(tr("Prices"))}" '
                    'buttons {"OK"} default button "OK"'],
                   capture_output=True)


def play_sound(name):
    path = f"/System/Library/Sounds/{name}.aiff"
    if name and os.path.exists(path):
        subprocess.Popen(["/usr/bin/afplay", path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def notify(title, text):
    subprocess.run(["/usr/bin/osascript", "-e",
                    f'display notification "{esc(text)}" with title "{esc(title)}"'],
                   capture_output=True)
    play_sound(load_conf().get("sound"))


def find(conf, sym):
    for t in conf["tickers"]:
        if t["sym"] == sym:
            return t
    return None


def parse_num(s):
    return float(s.replace(",", ".").replace(" ", "").replace("$", ""))


def handle(args):
    conf = load_conf()
    cmd = args[0]
    sym = args[1] if len(args) > 1 else None
    t = find(conf, sym) if sym else None

    if cmd == "set_style" and sym in ("dot", "replace", "off"):
        conf["bar_style"] = sym
    elif cmd == "set_lang" and sym in ("auto", "en", "ru"):
        conf["lang"] = sym
    elif cmd == "toggle_total":
        conf["show_total"] = not conf["show_total"]
    elif cmd == "toggle_alerts":
        conf["alerts"] = not conf["alerts"]
    elif cmd == "toggle_div_alerts":
        conf["div_alerts"] = not conf["div_alerts"]
    elif cmd == "set_sound":
        conf["sound"] = None if sym == "off" else sym
        play_sound(conf["sound"])  # short preview
    elif cmd == "set_alert_pct":
        v = ask(tr("Daily-move notification threshold, %"), f"{conf['alert_pct']:g}")
        try:
            if v is not None and parse_num(v) > 0:
                conf["alert_pct"] = parse_num(v)
        except ValueError:
            message(tr("A number is required, e.g. 5"))
    elif cmd == "set_qty" and t:
        v = ask(tr("How many {sym} do you hold? (empty or 0 = exclude from total)", sym=sym),
                fmt_qty(t["qty"]) if t["qty"] else "")
        if v is not None:
            try:
                t["qty"] = max(parse_num(v), 0) if v else 0
            except ValueError:
                message(tr("A number is required, e.g. 0.25"))
    elif cmd == "set_cost" and t:
        v = ask(tr("Average buy price of {sym}, $ (empty = no P/L)", sym=sym),
                fmt_qty(t["cost"]) if t["cost"] else "")
        if v is not None:
            try:
                t["cost"] = max(parse_num(v), 0) if v else 0
            except ValueError:
                message(tr("A number is required, e.g. 48.5"))
    elif cmd == "set_icon" and t:
        v = ask(tr("Icon for {sym} (a symbol or short text)", sym=sym), t.get("icon", sym))
        if v and clean_text(v):
            t["icon"] = clean_text(v)
    elif cmd == "toggle_bar" and t:
        t["bar"] = not t["bar"]
    elif cmd == "set_interval" and t:
        t["interval"] = None if args[2] == "auto" else int(args[2])
    elif cmd == "add_alert" and t:
        e = (load_json(CACHE, {}) or {}).get(sym)
        has_price = isinstance(e, dict) and "price" in e
        now_txt = tr("Now: {price}\n", price=fmt_price(e["price"], e["cur"])) if has_price else ""
        v = ask(tr("Notify when {sym} reaches a price.\n{now}Enter the full price, e.g. 40000 — you will be "
                   "notified when the price reaches it (from above or below).", sym=sym, now=now_txt))
        if v:
            try:
                level = parse_num(v)
                if level <= 0:
                    raise ValueError
                direction = None
                if has_price:
                    direction = "above" if level >= e["price"] else "below"
                t["alerts"].append({"dir": direction, "price": level})
            except ValueError:
                message(tr("A full number is required, e.g. 40000"))
    elif cmd == "del_alert" and t:
        i = int(args[2])
        if 0 <= i < len(t["alerts"]):
            del t["alerts"][i]
    elif cmd == "remove" and t:
        if confirm(tr("Remove {sym} from the list?", sym=sym), tr("Remove")):
            conf["tickers"].remove(t)
    elif cmd == "add":
        v = ask(tr("Yahoo Finance ticker (e.g. ETH-USD, SPY, AAPL, ^GSPC)"))
        if v:
            v = v.upper().strip()
            if not SYMBOL_RE.match(v):
                message(tr("Invalid ticker. Letters, digits and . - = ^ are allowed"))
            elif find(conf, v):
                message(tr("{sym} is already in the list", sym=v))
            else:
                try:
                    entry = fetch(v)
                    conf["tickers"].append({"sym": v, "icon": v, "qty": 0, "cost": 0,
                                            "bar": False, "interval": None, "alerts": []})
                    cache = load_json(CACHE, {})
                    cache[v] = entry
                    save_json(CACHE, cache)
                except Exception:
                    message(tr("Could not fetch data for “{sym}”. Check the ticker on finance.yahoo.com", sym=v))
    elif cmd == "refresh_now":
        cache = load_json(CACHE, {})
        for e in cache.values():
            if isinstance(e, dict) and "ts" in e:
                e["ts"] = 0
        for e in (cache.get("_hist") or {}).values():
            e["ts"] = 0
        cache["_fail"] = {}
        save_json(CACHE, cache)
        return
    save_json(CONF, conf)


def act(*args):
    p = f'bash="{sys.executable}" param1="{SCRIPT}"'
    for i, a in enumerate(args, 2):
        p += f' param{i}="{a}"'
    return p + " terminal=false refresh=true"


# ---------- menu rendering ----------
def dict_of(cache, key):
    v = cache.get(key)
    cache[key] = v if isinstance(v, dict) else {}
    return cache[key]


def render():
    conf = load_conf()
    cache = load_json(CACHE, {})
    if not isinstance(cache, dict):
        cache = {}
    fails, hist, hfails = dict_of(cache, "_fail"), dict_of(cache, "_hist"), dict_of(cache, "_hfail")
    now = time.time()
    fresh = set()
    conf_dirty = False
    syms = [t["sym"] for t in conf["tickers"]]
    for store in (fails, hist, hfails):
        for k in [k for k in store if k not in syms]:
            del store[k]

    # --- refresh prices (respecting per-ticker intervals and the back-off after failures) ---
    for t in conf["tickers"]:
        sym = t["sym"]
        entry = cache.get(sym) if isinstance(cache.get(sym), dict) else None
        if entry and now - entry.get("ts", 0) < effective_interval(t, entry) - 10:
            continue
        if sym in fails and now - fails[sym]["ts"] < FAIL_BACKOFF:
            continue
        try:
            cache[sym] = fetch(sym)
            fresh.add(sym)
            fails.pop(sym, None)
        except FetchError as e:
            fails[sym] = {"ts": now, "err": str(e), "net": e.net}

    # --- refresh yearly data and dividends (every 6 hours) ---
    new_divs = []
    for t in conf["tickers"]:
        sym = t["sym"]
        h = hist.get(sym)
        if h and now - h["ts"] < HIST_EVERY:
            continue
        if sym in hfails and now - hfails[sym] < HIST_BACKOFF:
            continue
        if sym not in cache or not isinstance(cache.get(sym), dict):
            continue
        try:
            nh = fetch_hist(sym)
            if h is not None and nh["divs"]:
                old_last = max([d[0] for d in h.get("divs", [])] or [0])
                new_divs += [(t, d) for d in nh["divs"] if d[0] > old_last]
            hist[sym] = nh
            hfails.pop(sym, None)
        except FetchError:
            hfails[sym] = now

    # --- notifications ---
    alerts = cache.get("_alerts") if isinstance(cache.get("_alerts"), dict) else {}
    today = datetime.now().strftime("%Y-%m-%d")
    alerts = {k: v for k, v in alerts.items() if v == today}
    for t in conf["tickers"]:
        e = cache.get(t["sym"])
        if t["sym"] not in fresh or not isinstance(e, dict):
            continue
        # big daily move (once per ticker and direction per day)
        if conf["alerts"] and abs(e["pct"]) >= conf["alert_pct"]:
            key = f"{t['sym']}|{'up' if e['pct'] > 0 else 'down'}"
            if key not in alerts:
                alerts[key] = today
                notify(f"{t['icon']} {t['sym']} {'▲' if e['pct'] > 0 else '▼'} {abs(e['pct']):.2f}%",
                       tr("Price {price} (threshold {th}%)", price=fmt_price(e["price"], e["cur"]),
                          th=f"{conf['alert_pct']:g}"))
        # custom price levels (one-shot)
        left = []
        for al in t["alerts"]:
            if not al.get("dir"):  # direction not known yet: derive it from the current price
                al["dir"] = "above" if al["price"] >= e["price"] else "below"
                conf_dirty = True
            hit = e["price"] >= al["price"] if al["dir"] == "above" else e["price"] <= al["price"]
            if hit:
                notify(tr("{icon} {sym} reached {price}", icon=t["icon"], sym=t["sym"],
                          price=fmt_price(al["price"], e["cur"])),
                       tr("Now {price}", price=fmt_price(e["price"], e["cur"])))
                conf_dirty = True
            else:
                left.append(al)
        t["alerts"] = left
    if conf["div_alerts"]:
        for t, d in new_divs:
            extra = tr(" · ≈ {v} on your position", v=fmt_price(d[1] * t["qty"])) if t["qty"] > 0 else ""
            notify(tr("{icon} {sym}: new dividend", icon=t["icon"], sym=t["sym"]),
                   tr("{amt} per share{extra}", amt=fmt_price(d[1]), extra=extra))
    if conf_dirty:
        save_json(CONF, conf)
    cache["_alerts"] = alerts
    save_json(CACHE, cache)

    # --- helpers ---
    def entry_of(t):
        e = cache.get(t["sym"])
        return e if isinstance(e, dict) else None

    def net_stale(t):
        e, f = entry_of(t), fails.get(t["sym"])
        return bool(e and f and f.get("net") and now - e["ts"] > max(600, 2 * effective_interval(t, e)))

    total = day_prev = basis = basis_value = 0.0
    for t in conf["tickers"]:
        e = entry_of(t)
        if e and t["qty"] > 0 and e["cur"] == "USD":
            total += t["qty"] * e["price"]
            day_prev += t["qty"] * e["prev"]
            if t["cost"] > 0:
                basis += t["qty"] * t["cost"]
                basis_value += t["qty"] * e["price"]

    # --- menu bar line ---
    bar_t = [t for t in conf["tickers"] if t["bar"]]
    parts = []
    if bar_t and all(net_stale(t) for t in bar_t):
        parts.append(tr("⚠︎ no network"))
    else:
        for t in bar_t:
            e = entry_of(t)
            if not e:
                parts.append(f"{t['icon']} —")
            elif net_stale(t):
                parts.append(f"{t['icon']} ⚠︎")
            else:
                stale = "~" if t["sym"] in fails else ""
                # No dot while the exchange is closed: the move is stale, so show the bare icon.
                dot = "" if e["state"] == "closed" else ("🟢" if e["pct"] >= 0 else "🔴")
                style = conf["bar_style"]
                if not dot or style == "off":
                    head = t["icon"]
                elif style == "replace":
                    head = dot
                else:
                    head = f"{dot} {t['icon']}"
                parts.append(f"{head} {stale}{fmt_bar_price(e['price'])}")
        if conf["show_total"] and total > 0:
            mark = "~" if any(net_stale(t) for t in conf["tickers"] if t["qty"] > 0) else ""
            parts.append(f"Σ {mark}{fmt_compact(total)}")
    print("   ".join(parts) if parts else tr("Prices"))
    print("---")

    # --- dropdown ---
    sub = "size=12 color=" + GRAY
    for t in conf["tickers"]:
        sym, e = t["sym"], entry_of(t)
        link = f"href=https://finance.yahoo.com/quote/{urllib.parse.quote(sym)}"
        if not e:
            print(f"{tr('{icon} {sym}: no data', icon=t['icon'], sym=sym)} | color={GRAY}")
            if sym in fails:
                print(f"↳ {fails[sym]['err']} | {sub}")
            continue
        price, cur = e["price"], e["cur"]
        color = GREEN if e["pct"] >= 0 else RED
        arrow = "▲" if e["pct"] >= 0 else "▼"
        print(f"{t['icon']} {sym}   {fmt_price(price, cur)}   {arrow} {abs(e['pct']):.2f}% | color={color} {link}")

        h = hist.get(sym)
        if t["qty"] > 0:
            day = t["qty"] * (price - e["prev"])
            print(tr("↳ Position: {qty} × {price} = {value}  ({day} today)", qty=fmt_qty(t["qty"]),
                     price=fmt_price(price, cur), value=fmt_price(t["qty"] * price, cur),
                     day=fmt_signed(day, cur)) + f" | {sub}")
        if t["cost"] > 0:
            pl_pct = (price / t["cost"] - 1) * 100
            pl = fmt_pct(pl_pct)
            if t["qty"] > 0:
                pl = f"{fmt_signed(t['qty'] * (price - t['cost']), cur)} ({fmt_pct(pl_pct)})"
            print(tr("↳ P/L: {pl} vs. average {cost}", pl=pl, cost=fmt_price(t["cost"], cur))
                  + f" | size=12 color={GREEN if pl_pct >= 0 else RED}")
        if h:
            per = [f"{tr(name)} {fmt_pct((price / h[k] - 1) * 100)}"
                   for k, name in (("w", "week"), ("m", "month"), ("y", "year")) if h.get(k)]
            if per:
                print(f"↳ {'  ·  '.join(per)} | {sub}")
            if h.get("hi"):
                hi = max(h["hi"], price)
                print(tr("↳ From 52-week high: {pct} (high {hi})", pct=fmt_pct((price / hi - 1) * 100),
                         hi=fmt_price(hi, cur)) + f" | {sub}")
            divs = h.get("divs") or []
            if divs:
                last_ts, last_amt = divs[-1]
                line = tr("↳ Dividend: {amt} (ex-date {date})", amt=fmt_price(last_amt, cur), date=fmt_date(last_ts))
                year = [d for d in divs if d[0] >= now - 365 * 86400]
                if len(year) >= 2:  # estimate the next ex-date from the past payment frequency
                    step = 365 / len(year) * 86400
                    nxt = last_ts + step
                    while nxt < now - 5 * 86400:
                        nxt += step
                    line += tr("  ·  next ≈ {date}", date=fmt_date(nxt))
                print(f"{line} | {sub}")
                if year:
                    s12 = sum(d[1] for d in year)
                    line = tr("↳ Last 12 months: {total} per share, yield {y}", total=fmt_price(s12, cur),
                              y=f"{s12 / price * 100:.1f}%")
                    if t["qty"] > 0:
                        line += tr("  ·  ≈ {inc}/year on your position", inc=fmt_price(s12 * t["qty"], cur))
                    print(f"{line} | {sub}")
        label = tr(STATE_LABEL.get(e["state"], ""))
        if e["state"] in ("pre", "post") and e.get("ext"):
            ch = f"{(e['ext'] - price) / price * 100:+.2f}%"
            print(tr("↳ {label}: {price} ({ch} vs. close)", label=label, price=fmt_price(e["ext"], cur), ch=ch)
                  + f" | {sub}")
        elif label:
            print(f"↳ {label} | {sub}")
        upd = datetime.fromtimestamp(e["ts"]).strftime("%H:%M")
        note = tr("updated {time}, every {every}", time=upd, every=interval_name(effective_interval(t, e)))
        if sym in fails:
            note += tr(" · error: {err}", err=fails[sym]["err"])
        print(f"↳ {note} | {sub}")

    if total > 0:
        day = total - day_prev
        pct = day / day_prev * 100 if day_prev else 0
        print("---")
        print(tr("Σ Total: {total}   {day} ({pct}) today", total=f"${total:,.2f}", day=fmt_signed(day),
                 pct=f"{pct:+.2f}%") + f" | color={GREEN if day >= 0 else RED}")
        if basis > 0:
            pl = basis_value - basis
            print(tr("Σ P/L: {pl} ({pct}) on positions with a buy price", pl=fmt_signed(pl),
                     pct=fmt_pct(pl / basis * 100)) + f" | color={GREEN if pl >= 0 else RED}")

    # --- settings ---
    print("---")
    # the parent item gets an explicit no-op action so SwiftBar always renders it as enabled
    print(f"{tr('⚙︎ Settings')} | bash=/usr/bin/true terminal=false")

    def chk(on):
        return " checked=true" if on else ""

    print("--" + tr("Up/down indicator in the bar"))
    for key, name in (("dot", "🟢 Ⓠ 49.0 — dot before the icon"), ("replace", "🟢 49.0 — dot instead of the icon"),
                      ("off", "Ⓠ 49.0 — no indicator")):
        print(f"----{tr(name)} | {act('set_style', key)}" + chk(conf["bar_style"] == key))
    print(f"--{tr('Show total value in the bar')} | {act('toggle_total')}" + chk(conf["show_total"]))
    print(f"--{tr('Notifications for big daily moves')} | {act('toggle_alerts')}" + chk(conf["alerts"]))
    th = f"{conf['alert_pct']:g}"
    print(f"--{tr('Notification threshold: {pct}% …', pct=th)} | {act('set_alert_pct')}")
    print(f"--{tr('Notifications for new dividends')} | {act('toggle_div_alerts')}" + chk(conf["div_alerts"]))
    print("--" + tr("Notification sound"))
    print(f"----{tr('No sound')} | {act('set_sound', 'off')}" + chk(not conf.get("sound")))
    for snd in SOUNDS:
        print(f"----{snd} | {act('set_sound', snd)}" + chk(conf.get("sound") == snd))
    print("--" + tr("Language"))
    for key, name in (("auto", tr("Auto (system)")), ("en", "English"), ("ru", "Русский")):
        print(f"----{name} | {act('set_lang', key)}" + chk(conf.get("lang", "auto") == key))
    print("-----")
    for t in conf["tickers"]:
        sym, e = t["sym"], entry_of(t)
        qty = fmt_qty(t["qty"]) if t["qty"] else tr("not set")
        cost_label = (tr("Average buy price: {v} …", v=fmt_price(t["cost"])) if t["cost"]
                      else tr("Average buy price: not set …"))
        print(f"--{t['icon']} {sym}")
        print(f"----{tr('Quantity: {v} …', v=qty)} | {act('set_qty', sym)}")
        print(f"----{cost_label} | {act('set_cost', sym)}")
        print(f"----{tr('Icon: {icon} …', icon=t['icon'])} | {act('set_icon', sym)}")
        print(f"----{tr('Show in the bar')} | {act('toggle_bar', sym)}" + chk(t["bar"]))
        print("----" + tr("Price alerts"))
        for i, al in enumerate(t["alerts"]):
            print(f"------{tr('Remove level {price}', price=fmt_price(al['price']))} | {act('del_alert', sym, i)}")
        print(f"------{tr('Add level …')} | {act('add_alert', sym)}")
        print("----" + tr("Refresh interval"))
        print(f"------{tr('Auto (crypto — 1 min, stocks/ETFs — 1 hour)')} | {act('set_interval', sym, 'auto')}"
              + chk(not t.get("interval")))
        for secs in INTERVALS:
            print(f"------{tr('Every {name}', name=interval_name(secs))} | {act('set_interval', sym, secs)}"
                  + chk(t.get("interval") == secs))
        print(f"----{tr('Remove from list')} | {act('remove', sym)}")
    print("-----")
    print(f"--{tr('Add ticker …')} | {act('add')}")
    print(f"--{tr('Refresh now')} | {act('refresh_now')}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        handle(sys.argv[1:])
    else:
        render()
