#!/usr/bin/env python3
# <xbar.title>Prices: QQQI, BTC and more</xbar.title>
# <xbar.version>v1.6.0</xbar.version>
# <xbar.desc>Stock, ETF and crypto prices in the menu bar: portfolio, P/L, dividends, alerts and settings</xbar.desc>
# <xbar.dependencies>python3, curl</xbar.dependencies>
# <swiftbar.hideAbout>true</swiftbar.hideAbout>
# <swiftbar.hideRunInTerminal>true</swiftbar.hideRunInTerminal>
# <swiftbar.hideLastUpdated>true</swiftbar.hideLastUpdated>
# <swiftbar.hideDisablePlugin>true</swiftbar.hideDisablePlugin>
# <swiftbar.hideSwiftBar>true</swiftbar.hideSwiftBar>

"""SwiftBar plugin: prices in the macOS menu bar. See README.md for details.

The plugin is a single file (SwiftBar runs it as is, and updates replace it as one signed file). Its sections, in
order: constants, data shapes, localization, sanitizing, logging, storage, data (Yahoo requests), formatting,
updates, dialogs and notifications, menu commands, one run of the plugin (state, refreshing, notifications,
saving) and menu rendering."""

from __future__ import annotations

import ast
import contextlib
import copy
import fcntl
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable, NamedTuple, TypedDict, cast

__version__ = "1.6.0"

HOME = os.path.expanduser("~")
CONF = os.path.join(HOME, ".config", "swiftbar_prices.json")
CACHE = os.path.join(HOME, ".cache", "swiftbar_prices.json")
BACKUP = os.path.join(HOME, ".cache", "swiftbar_prices.previous.py")  # previous version, for manual rollback
CONF_BACKUP = os.path.join(HOME, ".cache", "swiftbar_prices.config.previous.json")  # settings before an import
LOG = os.path.join(HOME, ".cache", "swiftbar_prices.log")
LOG_MAX = 100_000  # bytes; the log is rotated once into LOG + ".1", so it never grows past about twice this
DEBUG_ENV = "SWIFTBAR_PRICES_DEBUG"  # set to 1 to also log routine failures (network, rate limits)
SCRIPT = os.path.abspath(__file__)
HOSTS = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]
UA = "Mozilla/5.0"  # Yahoo rejects long browser-like User-Agent strings with HTTP 429
GREEN, RED, GRAY = "#30B94D", "#E5484D", "#8E8E93"

REPO = "rQC2Qm7p7U/swiftbar-prices"
UPDATE_EVERY = 6 * 3600  # how often to look for a new release
TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")
# Releases are signed offline with this ed25519 key (ssh-keygen -Y sign -n swiftbar-prices); the plugin only
# installs a downloaded file whose signature verifies against it.
SIGN_NAMESPACE = "swiftbar-prices"
SIGN_PRINCIPAL = "release"
RELEASE_PUBKEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHLCyjKuBRVgpCcgVGB3ErHFweeKCNNGnKs/Q0nUc5cl"
ASSET, ASSET_SIG = "prices.1m.py", "prices.1m.py.sig"

HIST_EVERY = 6 * 3600  # how often to refresh the yearly data and dividends
MAX_PARALLEL = 6  # simultaneous Yahoo requests
FAIL_BACKOFF = 300  # pause after a failed price request
HIST_BACKOFF = 3600  # pause after a failed history request
FX_EVERY = 3600  # how often to refresh the exchange rates used for the portfolio total
NET_CODES = {6, 7, 28, 35, 52, 56}  # curl exit codes meaning "no network" / timeout

DEFAULT_CONF: dict[str, Any] = {
    "tickers": [
        {"sym": "QQQI", "icon": "Ⓠ", "qty": 0, "cost": 0, "bar": True, "interval": None, "alerts": []},
        {"sym": "BTC-USD", "icon": "₿", "qty": 0, "cost": 0, "bar": True, "interval": None, "alerts": []},
    ],
    "lang": "auto",  # "auto" (system language), "en", "ru", "sr" or "ro"
    "bar_style": "dot",  # up/down indicator: "dot" (🟢 Ⓠ), "replace" (🟢 instead of the icon), "off"
    "show_total": True,  # total portfolio value in the bar
    "alerts": True,  # notifications for big daily moves
    "alert_pct": 5.0,  # daily-move threshold, %
    "div_alerts": True,  # notifications for new dividends
    "sound": "Glass",  # notification sound (None = silent)
}


INTERVALS = [60, 300, 900, 3600, 14400]
# fmt: off
SOUNDS = [
    "Glass", "Ping", "Hero", "Funk", "Submarine", "Sosumi", "Basso",
    "Blow", "Bottle", "Frog", "Morse", "Pop", "Purr", "Tink",
]
# fmt: on
SOUND_RE = re.compile(r"[A-Za-z0-9 _-]{1,40}")  # a file name in /System/Library/Sounds, never a path
CUR = {"USD": "$", "EUR": "€", "GBP": "£"}


# ---------- data shapes ----------
class Alert(TypedDict):
    dir: str | None  # "above" / "below" / None (not known yet)
    price: float


class _TickerRequired(TypedDict):
    sym: str
    icon: str
    qty: float
    cost: float
    bar: bool
    interval: int | None
    alerts: list[Alert]


class Ticker(_TickerRequired, total=False):
    fmt: str | None  # bar price format, one of BAR_MODES (None = automatic)


class Conf(TypedDict):
    tickers: list[Ticker]
    lang: str
    bar_style: str
    show_total: bool
    alerts: bool
    alert_pct: float
    div_alerts: bool
    sound: str | None


class Entry(TypedDict):
    """The latest price of a ticker, as cached."""

    price: float
    prev: float
    pct: float
    kind: str  # "crypto" / "stock"
    state: str
    ext: float | None
    cur: str
    ts: float


class Totals(NamedTuple):
    """Portfolio totals in USD."""

    total: float  # value of the positions
    day_prev: float  # the same positions at the previous close
    basis: float  # cost basis of the positions that have a buy price
    basis_value: float  # current value of those positions
    missing: list[str]  # tickers left out because no exchange rate is known yet
    rates: dict[str, float]  # USD per 1 unit of each foreign currency that is part of the total


class Hist(TypedDict):
    """A year of daily data of a ticker, as cached."""

    w: float | None
    m: float | None
    y: float | None
    hi: float | None
    divs: list[list[float]]  # [ex-date timestamp, amount]
    ts: float


# ---------- localization ----------
# English strings are the keys; Russian ("ru"), Serbian Latin ("sr") and Romanian ("ro")
# translations are looked up by language.
# fmt: off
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
    "↳ Not in the total, no exchange rate yet: {syms}": "↳ Не вошло в итог, курс валюты пока неизвестен: {syms}",
    "↳ Converted to USD at: {rates}": "↳ Пересчитано в USD по курсу: {rates}",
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
    "Auto (system)": "Авто (как в системе)",
    "Quantity: {v} …": "Количество: {v} …", "not set": "не задано",
    "Average buy price: {v} …": "Средняя цена покупки: {v} …",
    "Average buy price: not set …": "Средняя цена покупки: не задана …",
    "Icon: {icon} …": "Значок: {icon} …", "Show in the bar": "Показывать в баре",
    "Price alerts": "Уведомления по цене", "Remove level {price}": "Удалить уровень {price}",
    "Add level …": "Добавить уровень …", "Refresh interval": "Обновлять",
    "Auto (crypto — 1 min, stocks/ETFs — 1 hour)": "Авто (крипто — 1 мин, акции/ETF — 1 час)",
    "Every {name}": "Раз в {name}", "Remove from list": "Удалить из списка",
    "Change ticker …": "Сменить тикер …",
    "Bar price: auto ({v})": "Цена в баре: авто ({v})",
    "◀ Fewer digits: {v}": "◀ Меньше знаков: {v}",
    "▶ More digits: {v}": "▶ Больше знаков: {v}",
    "Update to {v}? The plugin file will be replaced and reloaded.":
        "Обновить до {v}? Файл плагина будет заменён и перезагружен.",
    "Update": "Обновить",
    "Updated to {v}": "Обновлено до {v}",
    "Update failed. Try again later or reinstall from github.com/{repo}":
        "Не удалось обновить. Попробуйте позже или установите заново с github.com/{repo}",
    "⬆ Update to {v} …": "⬆ Обновить до {v} …",
    "Version {v}": "Версия {v}",
    "Add ticker …": "Добавить тикер …", "Refresh now": "Обновить сейчас",
    "Export settings …":
        "Экспорт настроек …",
    "Import settings …":
        "Импорт настроек …",
    "Export settings":
        "Экспорт настроек",
    "Select a settings file to import":
        "Выберите файл настроек для импорта",
    "Could not write the file":
        "Не удалось записать файл",
    "Settings exported to “{name}”":
        "Настройки сохранены в «{name}»",
    "This file has no valid settings":
        "В этом файле нет корректных настроек",
    "Import {n} tickers from “{name}” and replace your current settings? A copy of the current ones is kept.":
        "Импортировать тикеров: {n} из «{name}» и заменить текущие настройки? Копия текущих сохранится.",
    "Import":
        "Импортировать",
    "Settings imported: {n} tickers":
        "Настройки импортированы, тикеров: {n}",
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
    "Average buy price of {sym}, {cur} (empty = no P/L)":
        "Средняя цена покупки {sym}, {cur} (пусто — не считать прибыль)",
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
SR = {
    "Prices": "Cene", "Cancel": "Otkaži", "OK": "U redu", "Remove": "Ukloni",
    "no network": "nema mreže", "timeout": "istek vremena",
    "Yahoo rejected the request (rate limit?), retrying in 5 min":
        "Yahoo je odbio zahtev (moguće ograničenje), ponovni pokušaj za 5 min",
    "curl error {code}": "curl greška {code}", "data error ({kind})": "greška u podacima ({kind})",
    "1 min": "1 min", "5 min": "5 min", "15 min": "15 min", "1 hour": "1 sat", "4 hours": "4 sata",
    "Market open": "Tržište je otvoreno", "Pre-market": "Trgovanje pre otvaranja",
    "Post-market": "Trgovanje posle zatvaranja",
    "Market closed": "Tržište je zatvoreno", "Trades 24/7": "Trguje se 24/7",
    "Jan": "jan", "Feb": "feb", "Mar": "mar", "Apr": "apr", "May": "maj", "Jun": "jun",
    "Jul": "jul", "Aug": "avg", "Sep": "sep", "Oct": "okt", "Nov": "nov", "Dec": "dec",
    "week": "sedmica", "month": "mesec", "year": "godina",
    # menu
    "⚠︎ no network": "⚠︎ nema mreže",
    "{icon} {sym}: no data": "{icon} {sym}: nema podataka",
    "↳ Position: {qty} × {price} = {value}  ({day} today)": "↳ Pozicija: {qty} × {price} = {value}  ({day} danas)",
    "↳ P/L: {pl} vs. average {cost}": "↳ Dobit/gubitak: {pl} u odnosu na prosečnu cenu {cost}",
    "↳ From 52-week high: {pct} (high {hi})": "↳ Od godišnjeg maksimuma: {pct} (maks. {hi})",
    "↳ Dividend: {amt} (ex-date {date})": "↳ Dividenda: {amt} (ex-datum {date})",
    "  ·  next ≈ {date}": "  ·  sledeća ≈ {date}",
    "↳ Last 12 months: {total} per share, yield {y}": "↳ Poslednjih 12 meseci: {total} po akciji, prinos {y}",
    "  ·  ≈ {inc}/year on your position": "  ·  ≈ {inc}/godišnje na vašu poziciju",
    "↳ {label}: {price} ({ch} vs. close)": "↳ {label}: {price} ({ch} u odnosu na zatvaranje)",
    "updated {time}, every {every}": "ažurirano {time}, interval {every}",
    " · error: {err}": " · greška: {err}",
    "Σ Total: {total}   {day} ({pct}) today": "Σ Ukupno: {total}   {day} ({pct}) danas",
    "↳ Not in the total, no exchange rate yet: {syms}": "↳ Nije u ukupnom iznosu, kurs valute još nije poznat: {syms}",
    "↳ Converted to USD at: {rates}": "↳ Preračunato u USD po kursu: {rates}",
    "Σ P/L: {pl} ({pct}) on positions with a buy price":
        "Σ Dobit/gubitak: {pl} ({pct}) po pozicijama sa unetom kupovnom cenom",
    # settings menu
    "⚙︎ Settings": "⚙︎ Podešavanja",
    "Up/down indicator in the bar": "Indikator rasta/pada u traci menija",
    "🟢 Ⓠ 49.0 — dot before the icon": "🟢 Ⓠ 49.0 — tačka ispred ikone",
    "🟢 49.0 — dot instead of the icon": "🟢 49.0 — tačka umesto ikone",
    "Ⓠ 49.0 — no indicator": "Ⓠ 49.0 — bez indikatora",
    "Show total value in the bar": "Prikaži ukupnu vrednost u traci menija",
    "Notifications for big daily moves": "Obaveštenja o velikim dnevnim promenama",
    "Notification threshold: {pct}% …": "Prag obaveštenja: {pct}% …",
    "Notifications for new dividends": "Obaveštenja o novim dividendama",
    "Notification sound": "Zvuk obaveštenja", "No sound": "Bez zvuka",
    "Auto (system)": "Automatski (prema sistemu)",
    "Quantity: {v} …": "Količina: {v} …", "not set": "nije postavljeno",
    "Average buy price: {v} …": "Prosečna kupovna cena: {v} …",
    "Average buy price: not set …": "Prosečna kupovna cena: nije postavljena …",
    "Icon: {icon} …": "Ikona: {icon} …", "Show in the bar": "Prikaži u traci menija",
    "Price alerts": "Obaveštenja o ceni", "Remove level {price}": "Ukloni nivo {price}",
    "Add level …": "Dodaj nivo …", "Refresh interval": "Osvežavanje",
    "Auto (crypto — 1 min, stocks/ETFs — 1 hour)": "Automatski (kripto — 1 min, akcije/ETF — 1 sat)",
    "Every {name}": "Interval: {name}", "Remove from list": "Ukloni sa liste",
    "Change ticker …": "Promeni simbol …",
    "Bar price: auto ({v})": "Cena u traci: automatski ({v})",
    "◀ Fewer digits: {v}": "◀ Manje cifara: {v}",
    "▶ More digits: {v}": "▶ Više cifara: {v}",
    "Update to {v}? The plugin file will be replaced and reloaded.":
        "Ažurirati na {v}? Datoteka dodatka biće zamenjena i ponovo učitana.",
    "Update": "Ažuriraj",
    "Updated to {v}": "Ažurirano na {v}",
    "Update failed. Try again later or reinstall from github.com/{repo}":
        "Ažuriranje nije uspelo. Pokušajte kasnije ili instalirajte ponovo sa github.com/{repo}",
    "⬆ Update to {v} …": "⬆ Ažuriraj na {v} …",
    "Version {v}": "Verzija {v}",
    "Add ticker …": "Dodaj simbol …", "Refresh now": "Osveži odmah",
    "Export settings …":
        "Izvezi podešavanja …",
    "Import settings …":
        "Uvezi podešavanja …",
    "Export settings":
        "Izvoz podešavanja",
    "Select a settings file to import":
        "Izaberite datoteku podešavanja za uvoz",
    "Could not write the file":
        "Nije moguće upisati datoteku",
    "Settings exported to “{name}”":
        "Podešavanja su izvezena u „{name}”",
    "This file has no valid settings":
        "Ova datoteka ne sadrži važeća podešavanja",
    "Import {n} tickers from “{name}” and replace your current settings? A copy of the current ones is kept.":
        "Uvezi simbola: {n} iz „{name}” i zameni trenutna podešavanja? Kopija trenutnih se čuva.",
    "Import":
        "Uvezi",
    "Settings imported: {n} tickers":
        "Podešavanja su uvezena, simbola: {n}",
    # notifications
    "Price {price} (threshold {th}%)": "Cena {price} (prag {th}%)",
    "{icon} {sym} reached {price}": "{icon} {sym}: dostignuto {price}", "Now {price}": "Sada {price}",
    "{icon} {sym}: new dividend": "{icon} {sym}: nova dividenda",
    "{amt} per share{extra}": "{amt} po akciji{extra}",
    " · ≈ {v} on your position": " · ≈ {v} na vašu poziciju",
    # dialogs
    "Daily-move notification threshold, %": "Prag dnevne promene za obaveštenja, %",
    "A number is required, e.g. 5": "Potreban je broj, na primer 5",
    "How many {sym} do you hold? (empty or 0 = exclude from total)":
        "Koliko {sym} imate? (prazno ili 0 — ne uračunava se u ukupno)",
    "A number is required, e.g. 0.25": "Potreban je broj, na primer 0.25",
    "Average buy price of {sym}, {cur} (empty = no P/L)":
        "Prosečna kupovna cena {sym}, {cur} (prazno — bez dobiti/gubitka)",
    "A number is required, e.g. 48.5": "Potreban je broj, na primer 48.5",
    "Icon for {sym} (a symbol or short text)": "Ikona za {sym} (simbol ili kratak tekst)",
    "Notify when {sym} reaches a price.\n{now}Enter the full price, e.g. 40000 — you will be notified "
    "when the price reaches it (from above or below).":
        "Obaveštenje kada {sym} dostigne cenu.\n{now}Unesite cenu u punom iznosu, na primer 40000 — obaveštenje stiže "
        "kada cena dostigne taj nivo (odozgo ili odozdo).",
    "Now: {price}\n": "Sada: {price}\n",
    "A full number is required, e.g. 40000": "Potreban je broj u punom iznosu, na primer 40000",
    "Remove {sym} from the list?": "Ukloniti {sym} sa liste?",
    "Yahoo Finance ticker (e.g. ETH-USD, SPY, AAPL, ^GSPC)":
        "Yahoo Finance simbol (na primer ETH-USD, SPY, AAPL, ^GSPC)",
    "Invalid ticker. Letters, digits and . - = ^ are allowed":
        "Neispravan simbol. Dozvoljena su slova, cifre i . - = ^",
    "{sym} is already in the list": "{sym} je već na listi",
    "Could not fetch data for “{sym}”. Check the ticker on finance.yahoo.com":
        "Nije moguće preuzeti podatke za „{sym}“. Proverite simbol na finance.yahoo.com",
}
RO = {
    "Prices": "Prețuri", "Cancel": "Anulează", "OK": "OK", "Remove": "Elimină",
    "no network": "fără rețea", "timeout": "timp expirat",
    "Yahoo rejected the request (rate limit?), retrying in 5 min":
        "Yahoo a respins cererea (posibilă limită de cereri), reîncerc în 5 min",
    "curl error {code}": "eroare curl {code}", "data error ({kind})": "eroare de date ({kind})",
    "1 min": "1 min", "5 min": "5 min", "15 min": "15 min", "1 hour": "1 oră", "4 hours": "4 ore",
    "Market open": "Piața este deschisă", "Pre-market": "Înainte de deschidere", "Post-market": "După închidere",
    "Market closed": "Piața este închisă", "Trades 24/7": "Se tranzacționează 24/7",
    "Jan": "ian", "Feb": "feb", "Mar": "mar", "Apr": "apr", "May": "mai", "Jun": "iun",
    "Jul": "iul", "Aug": "aug", "Sep": "sep", "Oct": "oct", "Nov": "nov", "Dec": "dec",
    "week": "săptămână", "month": "lună", "year": "an",
    # menu
    "⚠︎ no network": "⚠︎ fără rețea",
    "{icon} {sym}: no data": "{icon} {sym}: fără date",
    "↳ Position: {qty} × {price} = {value}  ({day} today)": "↳ Poziție: {qty} × {price} = {value}  ({day} azi)",
    "↳ P/L: {pl} vs. average {cost}": "↳ Profit/pierdere: {pl} față de prețul mediu {cost}",
    "↳ From 52-week high: {pct} (high {hi})": "↳ Față de maximul pe 52 de săptămâni: {pct} (max. {hi})",
    "↳ Dividend: {amt} (ex-date {date})": "↳ Dividend: {amt} (data ex-dividend {date})",
    "  ·  next ≈ {date}": "  ·  următorul ≈ {date}",
    "↳ Last 12 months: {total} per share, yield {y}": "↳ Ultimele 12 luni: {total} pe acțiune, randament {y}",
    "  ·  ≈ {inc}/year on your position": "  ·  ≈ {inc}/an pentru poziția deținută",
    "↳ {label}: {price} ({ch} vs. close)": "↳ {label}: {price} ({ch} față de închidere)",
    "updated {time}, every {every}": "actualizat {time}, interval {every}",
    " · error: {err}": " · eroare: {err}",
    "Σ Total: {total}   {day} ({pct}) today": "Σ Total: {total}   {day} ({pct}) azi",
    "↳ Not in the total, no exchange rate yet: {syms}":
        "↳ Nu intră în total, cursul valutar nu este încă cunoscut: {syms}",
    "↳ Converted to USD at: {rates}": "↳ Convertit în USD la cursul: {rates}",
    "Σ P/L: {pl} ({pct}) on positions with a buy price":
        "Σ Profit/pierdere: {pl} ({pct}) la pozițiile cu preț de cumpărare",
    # settings menu
    "⚙︎ Settings": "⚙︎ Setări",
    "Up/down indicator in the bar": "Indicator de creștere/scădere în bara de meniu",
    "🟢 Ⓠ 49.0 — dot before the icon": "🟢 Ⓠ 49.0 — punct înaintea pictogramei",
    "🟢 49.0 — dot instead of the icon": "🟢 49.0 — punct în locul pictogramei",
    "Ⓠ 49.0 — no indicator": "Ⓠ 49.0 — fără indicator",
    "Show total value in the bar": "Afișează valoarea totală în bara de meniu",
    "Notifications for big daily moves": "Notificări pentru variații zilnice mari",
    "Notification threshold: {pct}% …": "Pragul notificărilor: {pct}% …",
    "Notifications for new dividends": "Notificări pentru dividende noi",
    "Notification sound": "Sunet de notificare", "No sound": "Fără sunet",
    "Auto (system)": "Automat (conform sistemului)",
    "Quantity: {v} …": "Cantitate: {v} …", "not set": "nespecificat",
    "Average buy price: {v} …": "Preț mediu de cumpărare: {v} …",
    "Average buy price: not set …": "Preț mediu de cumpărare: nespecificat …",
    "Icon: {icon} …": "Pictogramă: {icon} …", "Show in the bar": "Afișează în bara de meniu",
    "Price alerts": "Alerte de preț", "Remove level {price}": "Elimină nivelul {price}",
    "Add level …": "Adaugă nivel …", "Refresh interval": "Interval de actualizare",
    "Auto (crypto — 1 min, stocks/ETFs — 1 hour)": "Automat (cripto — 1 min, acțiuni/ETF-uri — 1 oră)",
    "Every {name}": "Interval: {name}", "Remove from list": "Elimină din listă",
    "Change ticker …": "Schimbă simbolul …",
    "Bar price: auto ({v})": "Preț în bară: automat ({v})",
    "◀ Fewer digits: {v}": "◀ Mai puține cifre: {v}",
    "▶ More digits: {v}": "▶ Mai multe cifre: {v}",
    "Update to {v}? The plugin file will be replaced and reloaded.":
        "Actualizați la {v}? Fișierul pluginului va fi înlocuit și reîncărcat.",
    "Update": "Actualizează",
    "Updated to {v}": "Actualizat la {v}",
    "Update failed. Try again later or reinstall from github.com/{repo}":
        "Actualizarea a eșuat. Încercați mai târziu sau reinstalați de pe github.com/{repo}",
    "⬆ Update to {v} …": "⬆ Actualizează la {v} …",
    "Version {v}": "Versiunea {v}",
    "Add ticker …": "Adaugă simbol …", "Refresh now": "Actualizează acum",
    "Export settings …":
        "Exportă setările …",
    "Import settings …":
        "Importă setările …",
    "Export settings":
        "Exportul setărilor",
    "Select a settings file to import":
        "Selectați fișierul de setări de importat",
    "Could not write the file":
        "Nu s-a putut scrie fișierul",
    "Settings exported to “{name}”":
        "Setările au fost exportate în „{name}”",
    "This file has no valid settings":
        "Acest fișier nu conține setări valide",
    "Import {n} tickers from “{name}” and replace your current settings? A copy of the current ones is kept.":
        "Importați {n} simboluri din „{name}” și înlocuiți setările curente? O copie a celor curente este păstrată.",
    "Import":
        "Importă",
    "Settings imported: {n} tickers":
        "Setările au fost importate, simboluri: {n}",
    # notifications
    "Price {price} (threshold {th}%)": "Preț {price} (prag {th}%)",
    "{icon} {sym} reached {price}": "{icon} {sym}: s-a atins {price}", "Now {price}": "Acum {price}",
    "{icon} {sym}: new dividend": "{icon} {sym}: dividend nou",
    "{amt} per share{extra}": "{amt} pe acțiune{extra}",
    " · ≈ {v} on your position": " · ≈ {v} pentru poziția deținută",
    # dialogs
    "Daily-move notification threshold, %": "Pragul variației zilnice pentru notificări, %",
    "A number is required, e.g. 5": "Este necesar un număr, de ex. 5",
    "How many {sym} do you hold? (empty or 0 = exclude from total)":
        "Câte unități de {sym} dețineți? (necompletat sau 0 — nu se include în total)",
    "A number is required, e.g. 0.25": "Este necesar un număr, de ex. 0.25",
    "Average buy price of {sym}, {cur} (empty = no P/L)":
        "Prețul mediu de cumpărare pentru {sym}, {cur} (necompletat — fără profit/pierdere)",
    "A number is required, e.g. 48.5": "Este necesar un număr, de ex. 48.5",
    "Icon for {sym} (a symbol or short text)": "Pictogramă pentru {sym} (un simbol sau text scurt)",
    "Notify when {sym} reaches a price.\n{now}Enter the full price, e.g. 40000 — you will be notified "
    "when the price reaches it (from above or below).":
        "Notificare când {sym} atinge un preț.\n{now}Introduceți prețul complet, de ex. 40000 — notificarea "
        "apare când prețul ajunge la acest nivel (de sus sau de jos).",
    "Now: {price}\n": "Acum: {price}\n",
    "A full number is required, e.g. 40000": "Este necesar numărul complet, de ex. 40000",
    "Remove {sym} from the list?": "Eliminați {sym} din listă?",
    "Yahoo Finance ticker (e.g. ETH-USD, SPY, AAPL, ^GSPC)":
        "Simbol Yahoo Finance (de ex. ETH-USD, SPY, AAPL, ^GSPC)",
    "Invalid ticker. Letters, digits and . - = ^ are allowed":
        "Simbol invalid. Sunt permise litere, cifre și . - = ^",
    "{sym} is already in the list": "{sym} este deja în listă",
    "Could not fetch data for “{sym}”. Check the ticker on finance.yahoo.com":
        "Nu s-au putut obține date pentru „{sym}”. Verificați simbolul pe finance.yahoo.com",
}
TRANSLATIONS = {"ru": RU, "sr": SR, "ro": RO}
# fmt: on
LANGS = ("en", "ru", "sr", "ro")
_LANG = "en"
_SYSTEM_LANG = None


def system_lang() -> str:
    """'ru', 'sr' or 'ro' if the first macOS preferred language is Russian, Serbian or Romanian, else 'en'."""
    global _SYSTEM_LANG
    if _SYSTEM_LANG is None:
        _SYSTEM_LANG = "en"
        try:
            out = subprocess.run(
                ["/usr/bin/defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True, timeout=3
            ).stdout
            m = re.search(r'\(\s*"?([A-Za-z]{2,3})', out)
            if m and m.group(1).lower() in ("ru", "sr", "ro"):
                _SYSTEM_LANG = m.group(1).lower()
        except (OSError, subprocess.SubprocessError) as e:  # language detection is best-effort
            log(f"cannot detect the system language: {e!r}", verbose=True)
    return _SYSTEM_LANG


def set_lang(conf: Conf) -> None:
    global _LANG
    choice = conf.get("lang", "auto")
    _LANG = choice if choice in LANGS else system_lang()


def tr(text: str, **kw: Any) -> str:
    if _LANG in TRANSLATIONS:
        text = TRANSLATIONS[_LANG].get(text, text)
    return text.format(**kw) if kw else text


# ---------- sanitizing ----------
SYMBOL_RE = re.compile(r"^[A-Z0-9.\-=^]{1,20}$")


def clean_text(s: Any, limit: int = 12) -> str:
    """Strip characters that could break or inject into SwiftBar menu lines."""
    s = "".join(ch for ch in str(s) if ch.isprintable() and ch not in "|\"'\\")
    return s.strip()[:limit]


def clean_currency(c: Any) -> str:
    return c if isinstance(c, str) and re.fullmatch(r"[A-Z]{3}", c) else "USD"


# Yahoo quotes some exchanges in a hundredth of the main unit: pence (London), South African cents, Israeli agorot.
SUBUNITS = {"GBp": "GBP", "GBX": "GBP", "ZAc": "ZAR", "ILA": "ILS"}


def currency_of(raw: Any) -> tuple[str, int]:
    """(ISO currency, divisor) for a currency as Yahoo reports it: prices in a subunit are divided by 100."""
    if isinstance(raw, str) and raw in SUBUNITS:
        return SUBUNITS[raw], 100
    return clean_currency(raw), 1


# ---------- logging ----------
def log(msg: str, exc: bool = False, verbose: bool = False) -> None:
    """Append a line to the log file (with the current traceback if `exc`). `verbose` messages, such as expected
    network failures, are only written when SWIFTBAR_PRICES_DEBUG=1. Logging never raises."""
    if verbose and os.environ.get(DEBUG_ENV) != "1":
        return
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} v{__version__} {msg}\n"
    if exc:
        line += traceback.format_exc()
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with contextlib.suppress(OSError):  # no log yet
            if os.path.getsize(LOG) > LOG_MAX:
                os.replace(LOG, LOG + ".1")
        fd = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(line)
    except (OSError, ValueError):
        return  # nowhere to write: nothing more to do


# ---------- storage ----------
def load_json(path: str, default: Any) -> Any:
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:  # unreadable or corrupt (a ValueError also covers bad JSON and bad encoding)
        log(f"cannot read {path}: {e!r}")
        return default


def write_json(path: str, data: Any) -> None:
    """Atomic write through a unique temp file, so concurrent runs never share or corrupt it. Raises on failure."""
    tmp = None
    try:
        directory = os.path.dirname(path)
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix="." + os.path.basename(path) + ".")  # mode 0600: owner-only
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp:
            with contextlib.suppress(OSError):
                os.unlink(tmp)


def save_json(path: str, data: Any) -> None:
    """write_json() that only logs a failure: saving is best-effort, the next run retries."""
    try:
        write_json(path, data)
    except (OSError, TypeError, ValueError) as e:
        log(f"cannot save {path}: {e!r}")


@contextlib.contextmanager
def locked(timeout=10.0):
    """Serialize read-modify-write cycles of the config and cache between concurrent runs.

    The lock is only held for the short merge-and-save step, never during network requests or dialogs. If it can't
    be taken within `timeout` seconds (stuck process, unwritable folder) we go on without it rather than hang."""
    fd = None
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        fd = os.open(CACHE + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    log("could not take the lock in time, going on without it")
                    break
                time.sleep(0.05)
    except OSError as e:  # locking is best-effort
        log(f"cannot create the lock file: {e!r}")
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)  # closing the descriptor releases the lock


def is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def clean_num(v: Any, default: float = 0, positive: bool = False) -> float:
    """`v` if it is a finite number (>= 0, or > 0 if `positive`), else `default`. Hand-edited configs must not crash."""
    return v if is_num(v) and (v > 0 if positive else v >= 0) else default


def clean_alerts(alerts: Any) -> list[Alert]:
    out: list[Alert] = []
    for a in alerts if isinstance(alerts, list) else []:
        if isinstance(a, dict) and is_num(a.get("price")) and a["price"] > 0:
            out.append({"dir": a.get("dir") if a.get("dir") in ("above", "below") else None, "price": a["price"]})
    return out


def clean_conf(conf: Any) -> Conf:
    """Coerce every setting to the type the rest of the code relies on, falling back to the defaults."""
    if "bar_style" not in conf:  # migrate the old boolean "bar_color" setting
        conf["bar_style"] = "dot" if conf.get("bar_color", True) else "off"
    for k, v in DEFAULT_CONF.items():
        if k != "tickers":
            conf.setdefault(k, v)
    for k in ("show_total", "alerts", "div_alerts"):
        if not isinstance(conf[k], bool):
            conf[k] = DEFAULT_CONF[k]
    if conf["lang"] not in ("auto",) + LANGS:
        conf["lang"] = DEFAULT_CONF["lang"]
    if conf["bar_style"] not in ("dot", "replace", "off"):
        conf["bar_style"] = DEFAULT_CONF["bar_style"]
    conf["alert_pct"] = clean_num(conf["alert_pct"], DEFAULT_CONF["alert_pct"], positive=True)
    if conf["sound"] is not None and not (isinstance(conf["sound"], str) and SOUND_RE.fullmatch(conf["sound"])):
        conf["sound"] = DEFAULT_CONF["sound"]
    conf["tickers"] = [t for t in conf["tickers"] if isinstance(t, dict) and SYMBOL_RE.match(str(t.get("sym", "")))]
    for t in conf["tickers"]:
        t.pop("shift", None)  # leftover of an earlier version of the bar-format setting
        t["icon"] = clean_text(t.get("icon") or t["sym"]) or t["sym"]
        t["qty"] = clean_num(t.get("qty"))
        t["cost"] = clean_num(t.get("cost"))
        t["bar"] = t["bar"] if isinstance(t.get("bar"), bool) else True
        t["interval"] = t.get("interval") if is_num(t.get("interval")) and t["interval"] > 0 else None
        t["alerts"] = clean_alerts(t.get("alerts"))
    return conf


def load_conf() -> Conf:
    conf = load_json(CONF, None)
    if not isinstance(conf, dict) or not isinstance(conf.get("tickers"), list):
        conf = copy.deepcopy(DEFAULT_CONF)
        save_json(CONF, conf)
    set_lang(clean_conf(conf))
    return conf


# ---------- data ----------
class FetchError(Exception):
    def __init__(self, msg: str, net: bool = False) -> None:
        super().__init__(msg)
        self.net = net


def data_error(e: Exception) -> FetchError:
    log(f"unexpected data from Yahoo: {e!r}", exc=True)
    return FetchError(tr("data error ({kind})", kind=e.__class__.__name__))


def get_chart(symbol: str, params: str) -> dict[str, Any]:
    last = FetchError("no host reachable")  # replaced by the first real error
    q = urllib.parse.quote(symbol)
    for host in HOSTS:
        url = f"https://{host}/v8/finance/chart/{q}?{params}"
        try:
            out = subprocess.run(
                [
                    "/usr/bin/curl",
                    "-s",
                    "-f",
                    "-m",
                    "10",
                    "--proto",
                    "=https",
                    "--max-filesize",
                    "5000000",
                    "-A",
                    UA,
                    url,
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            ).stdout
            return json.loads(out)["chart"]["result"][0]
        except subprocess.CalledProcessError as e:
            log(f"curl exit code {e.returncode} for {symbol} via {host}", verbose=True)
            if e.returncode in NET_CODES:
                raise FetchError(tr("no network"), True) from e  # the other host is just as unreachable
            elif e.returncode == 22:
                last = FetchError(tr("Yahoo rejected the request (rate limit?), retrying in 5 min"))
            else:
                last = FetchError(tr("curl error {code}", code=e.returncode))
        except subprocess.TimeoutExpired as e:
            log(f"timeout for {symbol} via {host}", verbose=True)
            raise FetchError(tr("timeout"), True) from e
        except (OSError, ValueError, KeyError, IndexError, TypeError) as e:  # curl missing, bad or unexpected JSON
            last = data_error(e)
    raise last


def fetch(symbol: str) -> Entry:
    res = get_chart(symbol, "range=1d&interval=5m&includePrePost=true")
    try:
        meta = res["meta"]
        price = meta["regularMarketPrice"]
        prev = meta.get("chartPreviousClose") or meta.get("previousClose") or price
        if not (is_num(price) and price > 0 and is_num(prev)):  # json.loads also accepts NaN and Infinity
            raise ValueError("invalid price")
        cur, div = currency_of(meta.get("currency"))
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
                closes = [x for x in res["indicators"]["quote"][0].get("close", []) if is_num(x)]
                ext = closes[-1] / div if closes else None
        return {
            "price": price / div,
            "prev": prev / div,
            "pct": (price - prev) / prev * 100 if prev else 0.0,
            "kind": kind,
            "state": state,
            "ext": ext,
            "cur": cur,
            "ts": now,
        }
    except Exception as e:
        raise data_error(e) from e


def fetch_hist(symbol: str) -> Hist:
    """One year of daily data: week/month/year change, 52-week high and dividends."""
    res = get_chart(symbol, "range=1y&interval=1d&events=div")
    try:
        now = time.time()
        stamps = res.get("timestamp") or []
        q = res["indicators"]["quote"][0]
        closes, highs = q.get("close") or [], q.get("high") or []
        pairs = [(t, c) for t, c in zip(stamps, closes) if is_num(c)]

        def ref(days, min_age=None):
            cand = [c for t, c in pairs if t <= now - days * 86400]
            if cand:
                return cand[-1]
            if min_age and pairs and pairs[0][0] <= now - min_age * 86400:
                return pairs[0][1]
            return None

        div = currency_of((res.get("meta") or {}).get("currency"))[1]
        raw_divs = (res.get("events", {}).get("dividends", {}) or {}).values()
        divs = sorted([d["date"], d["amount"] / div] for d in raw_divs)
        scaled = lambda v: v / div if v is not None else None
        return {
            "w": scaled(ref(7)),
            "m": scaled(ref(30)),
            "y": scaled(ref(365, 340)),
            "hi": scaled(max([h for h in highs if is_num(h)] or [0]) or None),
            "divs": divs,
            "ts": now,
        }
    except Exception as e:
        raise data_error(e) from e


def default_interval(kind: str) -> int:
    return 60 if kind == "crypto" else 3600


def effective_interval(t: Ticker, entry: Entry | None) -> int:
    return t.get("interval") or default_interval(entry["kind"] if entry else "stock")


# ---------- formatting ----------
def cs(cur: str) -> str:
    return CUR.get(cur, cur + " ")


def price_digits(p: float) -> int:
    """Decimals for a price below 1: 4, or more for tiny prices (SHIB, PEPE) so that 3 significant digits show."""
    return min(10, max(4, 2 - math.floor(math.log10(p)))) if p > 0 else 4


def fmt_bar_price(p: float) -> str:
    if p >= 10000:
        return f"{p / 1000:.1f}"
    if p >= 1000:
        return f"{p:,.0f}"
    return f"{p:,.{price_digits(p)}f}" if p < 1 else f"{p:,.1f}"


BAR_MODES = ["k", "int", "full"]  # 44.8k  >  44,767  >  44,767.58


def auto_mode(p: float) -> str:
    """The bar format that the automatic mode corresponds to for this price."""
    return "k" if p >= 10000 else "int"


def fmt_bar(p: float, mode: str | None = None) -> str:
    """Price for the menu bar: None = automatic, "k" = thousands, "int" = no cents, "full" = with cents."""
    if mode == "k" and p >= 1000:
        return f"{p / 1000:.1f}k"
    if mode == "full":
        return f"{p:,.{price_digits(p)}f}" if p < 1 else f"{p:,.2f}"
    if mode in ("k", "int"):
        return f"{p:,.{price_digits(p)}f}" if p < 1 else f"{p:,.0f}"
    return fmt_bar_price(p)


def fmt_price(p: float, cur: str = "USD") -> str:
    return f"{cs(cur)}{p:,.{price_digits(p)}f}" if p < 1 else f"{cs(cur)}{p:,.2f}"


def fmt_compact(v: float) -> str:
    if v >= 1e6:
        return f"${v / 1e6:.2f}M"
    if v >= 1000:
        return f"${v / 1000:.1f}k"
    return f"${v:,.0f}"


def fmt_signed(v: float, cur: str = "USD") -> str:
    return f"{'+' if v >= 0 else '−'}{cs(cur)}{abs(v):,.2f}"


def fmt_pct(p: float) -> str:
    return f"{'+' if p >= 0 else '−'}{abs(p):.1f}%"


def fmt_qty(q: float) -> str:
    return f"{q:g}"


def fmt_date(ts: float) -> str:
    d = datetime.fromtimestamp(ts)
    month = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.month - 1]
    return f"{d.day} {tr(month)}"


def interval_name(secs: int) -> str:
    names = {60: "1 min", 300: "5 min", 900: "15 min", 3600: "1 hour", 14400: "4 hours"}
    return tr(names[secs]) if secs in names else f"{secs} s"


STATE_LABEL = {
    "open": "Market open",
    "pre": "Pre-market",
    "post": "Post-market",
    "closed": "Market closed",
    "24/7": "Trades 24/7",
}


# ---------- updates ----------
def version_tuple(v: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(v))
    return tuple(int(x) for x in m.groups()) if m else None


def curl_bytes(url: str, limit: int = 1000000) -> bytes:
    cmd = [
        "/usr/bin/curl",
        "-s",
        "-f",
        "-L",
        "-m",
        "10",
        "--proto",
        "=https",
        "--proto-redir",
        "=https",
        "--max-filesize",
        str(limit),
        "-A",
        UA,
        url,
    ]
    return subprocess.run(cmd, capture_output=True, timeout=15, check=True).stdout


def fetch_latest_tag() -> str | None:
    """Tag of the latest GitHub release (e.g. "v1.3.0") if it carries a signed plugin file, else None."""
    rel = json.loads(curl_bytes(f"https://api.github.com/repos/{REPO}/releases/latest"))
    tag = rel.get("tag_name")
    names = {a.get("name") for a in rel.get("assets") or [] if isinstance(a, dict)}
    ok = isinstance(tag, str) and TAG_RE.match(tag) and {ASSET, ASSET_SIG} <= names
    return tag if ok else None


def verify_signature(data: bytes, sig: bytes) -> bool:
    """True only if `sig` is a valid ssh signature of `data` made by the release key."""
    with tempfile.TemporaryDirectory() as d:
        signers, sigfile = os.path.join(d, "signers"), os.path.join(d, "file.sig")
        with open(signers, "w") as f:
            f.write(f'{SIGN_PRINCIPAL} namespaces="{SIGN_NAMESPACE}" {RELEASE_PUBKEY}\n')
        with open(sigfile, "wb") as f:
            f.write(sig)
        r = subprocess.run(
            [
                "/usr/bin/ssh-keygen",
                "-Y",
                "verify",
                "-f",
                signers,
                "-I",
                SIGN_PRINCIPAL,
                "-n",
                SIGN_NAMESPACE,
                "-s",
                sigfile,
            ],
            input=data,
            capture_output=True,
            timeout=15,
        )
        return r.returncode == 0


def install_release(tag: str) -> None:
    """Download a release's signed plugin file, verify it and replace this script (keeping a backup copy)."""
    if not TAG_RE.match(tag):
        raise ValueError("bad tag")
    base = f"https://github.com/{REPO}/releases/download/{tag}/"
    data, sig = curl_bytes(base + ASSET, 5000000), curl_bytes(base + ASSET_SIG, 10000)
    if not verify_signature(data, sig):  # nothing from the download is parsed or run before this passes
        raise ValueError("bad signature")
    code = data.decode("utf-8")
    ast.parse(code)
    if not code.startswith("#!/usr/bin/env python3") or f'__version__ = "{tag[1:]}"' not in code:
        raise ValueError("unexpected file")
    new, current = version_tuple(tag), version_tuple(__version__)
    if not new or not current or new <= current:
        raise ValueError("not newer")  # no downgrades, even to a validly signed old release
    tmp = os.path.join(os.path.dirname(SCRIPT), "." + os.path.basename(SCRIPT) + ".new")  # hidden: SwiftBar skips it
    with open(tmp, "wb") as f:
        f.write(data)
    os.chmod(tmp, 0o755)  # noqa: S103 - the plugin must stay executable for SwiftBar
    try:
        os.makedirs(os.path.dirname(BACKUP), exist_ok=True)  # kept outside the plugin folder: SwiftBar runs files there
        shutil.copy2(SCRIPT, BACKUP)
    except OSError as e:  # the backup is a convenience
        log(f"cannot back up the current version: {e!r}")
    os.replace(tmp, SCRIPT)


# ---------- dialogs and notifications ----------
def esc(s: Any) -> str:
    """Escape a value for use inside an AppleScript string literal."""
    out = str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    out = out.replace("\t", "\\t")
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", "", out)  # any other control or line-separator character


def ask(prompt: str, default: str = "") -> str | None:
    script = (
        f'text returned of (display dialog "{esc(prompt)}" default answer "{esc(default)}" '
        f'with title "{esc(tr("Prices"))}" buttons {{"{esc(tr("Cancel"))}", "OK"}} default button "OK")'
    )
    r = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def choose_file(prompt: str, save_as: str | None = None) -> str | None:
    """Let the user pick a file to open, or, with `save_as` (a suggested name), a file to save to. None = cancelled."""
    if save_as is None:
        script = f'POSIX path of (choose file with prompt "{esc(prompt)}" of type {{"public.json"}})'
    else:
        script = f'POSIX path of (choose file name with prompt "{esc(prompt)}" default name "{esc(save_as)}")'
    r = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True)
    return r.stdout.strip() or None if r.returncode == 0 else None


def confirm(prompt: str, ok_label: str) -> bool:
    cancel = tr("Cancel")
    script = (
        f'display dialog "{esc(prompt)}" with title "{esc(tr("Prices"))}" '
        f'buttons {{"{esc(cancel)}", "{esc(ok_label)}"}} default button "{esc(cancel)}"'
    )
    return subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True).returncode == 0


def message(text: str) -> None:
    subprocess.run(
        [
            "/usr/bin/osascript",
            "-e",
            f'display dialog "{esc(text)}" with title "{esc(tr("Prices"))}" buttons {{"OK"}} default button "OK"',
        ],
        capture_output=True,
    )


def play_sound(name: str | None) -> None:
    path = f"/System/Library/Sounds/{name}.aiff"
    if name and SOUND_RE.fullmatch(name) and os.path.exists(path):
        subprocess.Popen(
            ["/usr/bin/afplay", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )


def notify(title: str, text: str, sound: str | None = None) -> None:
    subprocess.run(
        ["/usr/bin/osascript", "-e", f'display notification "{esc(text)}" with title "{esc(title)}"'],
        capture_output=True,
    )
    play_sound(sound)


def find(conf: Conf, sym: str) -> Ticker | None:
    return next((t for t in conf["tickers"] if t["sym"] == sym), None)


def parse_num(s: str) -> float:
    return float(s.replace(",", ".").replace(" ", "").replace("$", ""))


# ---------- menu commands ----------
# Each menu command is a small function registered by a decorator. `@command` ones are `fn(conf, sym, opt)`;
# `@ticker_command` ones need an existing ticker and are `fn(conf, t, opt)`. `sym` is the ticker or value named in
# the menu line ("" if absent), `opt` the optional third argument.
Handler = Callable[..., None]
COMMANDS: dict[str, dict[str, Any]] = {}


def register(name: str, ticker: bool, save: bool, own_alerts: bool) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        COMMANDS[name] = {"fn": fn, "ticker": ticker, "save": save, "own_alerts": own_alerts}
        return fn

    return deco


def command(name: str, save: bool = True) -> Callable[[Handler], Handler]:
    """Register a menu command. `save`: write the config afterwards."""
    return register(name, False, save, False)


def ticker_command(name: str, own_alerts: bool = False) -> Callable[[Handler], Handler]:
    """Register a command on an existing ticker (ignored if there is none). `own_alerts`: it edits price alerts itself,
    so a concurrent refresh must not overwrite them."""
    return register(name, True, True, own_alerts)


def ask_number(
    prompt: str, default: str, error: str, allow_empty: bool = False, positive: bool = False
) -> float | None:
    """Ask for a number. Returns it, or None if the dialog was cancelled, left empty or the input was invalid (an
    error message is shown for invalid input). An empty answer is 0 if `allow_empty`."""
    v = ask(prompt, default)
    if v is None or (not v and not allow_empty):
        return None
    try:
        n = parse_num(v) if v else 0.0
        if n < 0 or (positive and n == 0):
            raise ValueError
    except ValueError:
        message(error)
        return None
    return n


def cached_entry(sym: str) -> Entry | None:
    e: Any = (load_json(CACHE, {}) or {}).get(sym)
    return cast("Entry", e) if isinstance(e, dict) and "price" in e else None


@command("set_style")
def cmd_set_style(conf: Conf, sym: str, opt: str) -> None:
    if sym in ("dot", "replace", "off"):
        conf["bar_style"] = sym


@command("set_lang")
def cmd_set_lang(conf: Conf, sym: str, opt: str) -> None:
    if sym in ("auto",) + LANGS:
        conf["lang"] = sym


@command("toggle_total")
def cmd_toggle_total(conf: Conf, sym: str, opt: str) -> None:
    conf["show_total"] = not conf["show_total"]


@command("toggle_alerts")
def cmd_toggle_alerts(conf: Conf, sym: str, opt: str) -> None:
    conf["alerts"] = not conf["alerts"]


@command("toggle_div_alerts")
def cmd_toggle_div_alerts(conf: Conf, sym: str, opt: str) -> None:
    conf["div_alerts"] = not conf["div_alerts"]


@command("set_sound")
def cmd_set_sound(conf: Conf, sym: str, opt: str) -> None:
    if sym in ("", "off"):
        conf["sound"] = None
    elif SOUND_RE.fullmatch(sym):
        conf["sound"] = sym
    play_sound(conf["sound"])  # short preview


@command("set_alert_pct")
def cmd_set_alert_pct(conf: Conf, sym: str, opt: str) -> None:
    n = ask_number(
        tr("Daily-move notification threshold, %"),
        f"{conf['alert_pct']:g}",
        tr("A number is required, e.g. 5"),
        positive=True,
    )
    if n is not None:
        conf["alert_pct"] = n


@ticker_command("set_qty")
def cmd_set_qty(conf: Conf, t: Ticker, opt: str) -> None:
    n = ask_number(
        tr("How many {sym} do you hold? (empty or 0 = exclude from total)", sym=t["sym"]),
        fmt_qty(t["qty"]) if t["qty"] else "",
        tr("A number is required, e.g. 0.25"),
        allow_empty=True,
    )
    if n is not None:
        t["qty"] = n


@ticker_command("set_cost")
def cmd_set_cost(conf: Conf, t: Ticker, opt: str) -> None:
    e = cached_entry(t["sym"])
    n = ask_number(
        tr("Average buy price of {sym}, {cur} (empty = no P/L)", sym=t["sym"], cur=e["cur"] if e else "USD"),
        fmt_qty(t["cost"]) if t["cost"] else "",
        tr("A number is required, e.g. 48.5"),
        allow_empty=True,
    )
    if n is not None:
        t["cost"] = n


@ticker_command("set_icon")
def cmd_set_icon(conf: Conf, t: Ticker, opt: str) -> None:
    v = ask(tr("Icon for {sym} (a symbol or short text)", sym=t["sym"]), t.get("icon", t["sym"]))
    if v and clean_text(v):
        t["icon"] = clean_text(v)


@ticker_command("bar_fmt")
def cmd_bar_fmt(conf: Conf, t: Ticker, opt: str) -> None:
    e = cached_entry(t["sym"])
    if opt == "auto":
        t["fmt"] = None
    elif opt in ("-1", "1"):
        cur = t.get("fmt")
        now = cur if cur is not None and cur in BAR_MODES else auto_mode(e["price"] if e else 0)
        t["fmt"] = BAR_MODES[max(0, min(len(BAR_MODES) - 1, BAR_MODES.index(now) + int(opt)))]


@ticker_command("toggle_bar")
def cmd_toggle_bar(conf: Conf, t: Ticker, opt: str) -> None:
    t["bar"] = not t["bar"]


@ticker_command("set_interval")
def cmd_set_interval(conf: Conf, t: Ticker, opt: str) -> None:
    if opt == "auto":
        t["interval"] = None
    elif opt.isdigit() and int(opt) > 0:
        t["interval"] = int(opt)


@ticker_command("add_alert", own_alerts=True)
def cmd_add_alert(conf: Conf, t: Ticker, opt: str) -> None:
    e = cached_entry(t["sym"])
    now_txt = tr("Now: {price}\n", price=fmt_price(e["price"], e["cur"])) if e else ""
    level = ask_number(
        tr(
            "Notify when {sym} reaches a price.\n{now}Enter the full price, e.g. 40000 — you will be "
            "notified when the price reaches it (from above or below).",
            sym=t["sym"],
            now=now_txt,
        ),
        "",
        tr("A full number is required, e.g. 40000"),
        positive=True,
    )
    if level is not None:
        direction = ("above" if level >= e["price"] else "below") if e else None
        t["alerts"].append({"dir": direction, "price": level})


@ticker_command("del_alert", own_alerts=True)
def cmd_del_alert(conf: Conf, t: Ticker, opt: str) -> None:
    i = int(opt) if opt.isdigit() else -1
    if 0 <= i < len(t["alerts"]):
        del t["alerts"][i]


@ticker_command("remove")
def cmd_remove(conf: Conf, t: Ticker, opt: str) -> None:
    if confirm(tr("Remove {sym} from the list?", sym=t["sym"]), tr("Remove")):
        conf["tickers"].remove(t)


def add_or_change(conf: Conf, old: Ticker | None, sym: str) -> None:
    """Ask for a ticker and add it; if `old` is given, replace it in place instead."""
    v = ask(tr("Yahoo Finance ticker (e.g. ETH-USD, SPY, AAPL, ^GSPC)"), old["sym"] if old else "")
    if not v:
        return
    v = v.upper().strip()
    if not SYMBOL_RE.match(v):
        message(tr("Invalid ticker. Letters, digits and . - = ^ are allowed"))
    elif find(conf, v):
        if not (old and v == old["sym"]):
            message(tr("{sym} is already in the list", sym=v))
    else:
        try:
            entry = fetch(v)
        except Exception as e:
            log(f"cannot add {v}: {e!r}", verbose=True)
            message(tr("Could not fetch data for “{sym}”. Check the ticker on finance.yahoo.com", sym=v))
            return
        new: Ticker = {"sym": v, "icon": v, "qty": 0, "cost": 0, "bar": True, "interval": None, "alerts": []}
        if old:  # replace in place: keep the position and the bar setting
            new["bar"] = old["bar"]
            new["interval"] = old.get("interval")
            conf["tickers"][conf["tickers"].index(old)] = new
        else:
            conf["tickers"].append(new)
        with locked():
            cache = load_json(CACHE, {})
            cache[v] = entry
            save_json(CACHE, cache)


@command("add")
def cmd_add(conf: Conf, sym: str, opt: str) -> None:
    add_or_change(conf, None, sym)


@command("change")
def cmd_change(conf: Conf, sym: str, opt: str) -> None:
    add_or_change(conf, find(conf, sym), sym)


@command("update", save=False)
def cmd_update(conf: Conf, sym: str, opt: str) -> None:
    cache = load_json(CACHE, {})
    tag = (cache.get("_update") or {}).get("tag")
    if tag and confirm(tr("Update to {v}? The plugin file will be replaced and reloaded.", v=tag), tr("Update")):
        try:
            install_release(tag)
            message(tr("Updated to {v}", v=tag))
        except Exception as e:
            log(f"update to {tag} failed: {e!r}", exc=True)
            message(tr("Update failed. Try again later or reinstall from github.com/{repo}", repo=REPO))


@command("refresh_now", save=False)
def cmd_refresh_now(conf: Conf, sym: str, opt: str) -> None:
    with locked():
        cache = load_json(CACHE, {})
        for e in cache.values():
            if isinstance(e, dict) and "ts" in e:
                e["ts"] = 0
        for e in (cache.get("_hist") or {}).values():
            e["ts"] = 0
        for e in (cache.get("_fx") or {}).values():
            e["ts"] = 0
            e.pop("fail", None)
        cache["_fail"] = {}
        cache.pop("_update", None)  # also look for a new release again
        save_json(CACHE, cache)


EXPORT_NAME = "swiftbar-prices-settings.json"
IMPORT_MAX = 1_000_000  # bytes: a settings file is a few KB, anything much bigger is not one


def read_settings_file(path: str) -> Conf | None:
    """The cleaned settings in a JSON file, or None if it is not a usable settings file (or has no tickers)."""
    try:
        if os.path.getsize(path) > IMPORT_MAX:
            return None
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("tickers"), list):
        return None
    conf = clean_conf(data)
    return conf if conf["tickers"] else None


@command("export_conf", save=False)
def cmd_export_conf(conf: Conf, sym: str, opt: str) -> None:
    path = choose_file(tr("Export settings"), save_as=EXPORT_NAME)
    if not path:
        return
    if not path.lower().endswith(".json"):
        path += ".json"
    try:
        write_json(path, conf)
    except (OSError, TypeError, ValueError) as e:
        log(f"cannot export the settings to {path}: {e!r}")
        message(tr("Could not write the file"))
        return
    message(tr("Settings exported to “{name}”", name=os.path.basename(path)))


@command("import_conf", save=False)
def cmd_import_conf(conf: Conf, sym: str, opt: str) -> None:
    path = choose_file(tr("Select a settings file to import"))
    if not path:
        return
    new = read_settings_file(path)
    if new is None:
        message(tr("This file has no valid settings"))
        return
    n, name = len(new["tickers"]), os.path.basename(path)
    question = tr(
        "Import {n} tickers from “{name}” and replace your current settings? A copy of the current ones is kept.",
        n=n,
        name=name,
    )
    if not confirm(question, tr("Import")):
        return
    with locked():
        with contextlib.suppress(OSError):  # the copy is a safety net, not a requirement
            os.makedirs(os.path.dirname(CONF_BACKUP), exist_ok=True)
            shutil.copy2(CONF, CONF_BACKUP)
        save_json(CONF, new)
    message(tr("Settings imported: {n} tickers", n=n))


def handle(args: list[str]) -> None:
    """Run one menu command (`args` = command, ticker, option) and save the config. Malformed input is ignored."""
    conf = load_conf()
    name = args[0]
    sym = args[1] if len(args) > 1 else ""
    opt = args[2] if len(args) > 2 else ""  # a malformed command line must never crash the handler
    t = find(conf, sym) if sym else None

    spec = COMMANDS.get(name)
    if spec and not spec["ticker"]:
        spec["fn"](conf, sym, opt)
    elif spec and t:
        spec["fn"](conf, t, opt)
    if spec and not spec["save"]:
        return
    with locked():
        if not (spec and spec["own_alerts"]):
            # a refresh may have fired (and removed) price alerts while a dialog was open: keep its result
            current = {x["sym"]: x for x in load_conf()["tickers"]}
            for x in conf["tickers"]:
                if x["sym"] in current:
                    x["alerts"] = current[x["sym"]]["alerts"]
        save_json(CONF, conf)


# ---------- menu actions (click handlers in the menu lines) ----------
def menu_param(value: object) -> str:
    """A value for a SwiftBar `paramN="..."` attribute. SwiftBar has no escaping inside the quotes, so a quote,
    pipe, backslash or line break would end the attribute or the menu line (and could add attributes or lines of
    its own): such values are refused instead of being passed through."""
    text = str(value)
    if not text.isprintable() or any(ch in text for ch in '"\\|'):
        raise ValueError(f"unsafe menu parameter: {text!r}")
    return text


def act(*args: object) -> str:
    """The attributes of a menu line that runs this script with `args` when clicked."""
    p = f'bash="{menu_param(sys.executable)}" param1="{menu_param(SCRIPT)}"'
    for i, a in enumerate(args, 2):
        p += f' param{i}="{menu_param(a)}"'
    return p + " terminal=false refresh=true"


# ---------- one run of the plugin ----------
def dict_of(cache: dict[str, Any], key: str) -> dict[str, Any]:
    v = cache.get(key)
    cache[key] = v if isinstance(v, dict) else {}
    return cache[key]


def fetch_all(fn: Callable[[str], Any], syms: list[str]) -> dict[str, Any]:
    """Run fn(sym) for every symbol concurrently; returns {sym: result or FetchError}, in the order of `syms`."""

    def one(sym: str) -> Any:
        try:
            return fn(sym)
        except FetchError as e:
            log(f"{sym}: {e}", verbose=True)
            return e

    if len(syms) < 2:
        return {sym: one(sym) for sym in syms}
    with ThreadPoolExecutor(max_workers=min(len(syms), MAX_PARALLEL)) as pool:
        return dict(zip(syms, pool.map(one, syms)))


class Run:
    """State of one plugin run: settings, cached data and what this run changed (merged into the files on save)."""

    def __init__(self) -> None:
        self.conf = load_conf()
        self.cache: dict[str, Any] = load_json(CACHE, {})
        if not isinstance(self.cache, dict):
            self.cache = {}
        self.fails = dict_of(self.cache, "_fail")
        self.hist = dict_of(self.cache, "_hist")
        self.hfails = dict_of(self.cache, "_hfail")
        self.fx = dict_of(self.cache, "_fx")  # {"EUR": {"rate": USD per 1 EUR, "ts": ..., "fail": ts of a failure}}
        self.upd = dict_of(self.cache, "_update")
        self.now = time.time()
        self.fresh: set[str] = set()  # tickers whose price was fetched in this run
        # (store, sym) pairs this run modified: only these are merged into the file at the end
        self.changed: set[tuple[str, str]] = set()
        # (ticker, [ex-date, amount]) for dividends that appeared since the last history fetch
        self.new_divs: list[tuple[Ticker, list[float]]] = []
        self.alerts: dict[str, Any] = {}  # daily-move notifications already sent today
        # price-level alert changes to merge into the config file: levels that fired, directions that were resolved
        self.fired: set[tuple[str, float]] = set()
        self.resolved: dict[tuple[str, float], str] = {}
        self.conf_dirty = False
        self.upd_checked = False
        syms = [t["sym"] for t in self.conf["tickers"]]
        # prices of tickers that are no longer in the settings (removed, or replaced by an import)
        self.dropped = [k for k in self.cache if not k.startswith("_") and k not in syms]
        for name, store in (("_fail", self.fails), ("_hist", self.hist), ("_hfail", self.hfails)):
            for k in [k for k in store if k not in syms]:
                del store[k]
                self.changed.add((name, k))

    def entry_of(self, t: Ticker) -> Entry | None:
        e: Any = self.cache.get(t["sym"])
        return cast("Entry", e) if isinstance(e, dict) else None

    def net_stale(self, t: Ticker) -> bool:
        e, f = self.entry_of(t), self.fails.get(t["sym"])
        return bool(e and f and f.get("net") and self.now - e["ts"] > max(600, 2 * effective_interval(t, e)))

    @property
    def new_tag(self) -> str | None:
        return self.upd.get("tag")

    @property
    def has_update(self) -> bool:
        tag = self.new_tag
        return bool(tag and (version_tuple(tag) or ()) > (version_tuple(__version__) or ()))

    def usd_rate(self, cur: str) -> float | None:
        """USD per 1 unit of `cur`: 1 for USD, the last known exchange rate otherwise (None if there is none)."""
        if cur == "USD":
            return 1.0
        rate: Any = (self.fx.get(cur) or {}).get("rate")
        return rate if is_num(rate) and rate > 0 else None

    def totals(self) -> Totals:
        """Portfolio totals in USD; positions in other currencies are converted at the latest exchange rate."""
        total = day_prev = basis = basis_value = 0.0
        missing: list[str] = []
        rates: dict[str, float] = {}
        for t in self.conf["tickers"]:
            e = self.entry_of(t)
            if not e or t["qty"] <= 0:
                continue
            rate = self.usd_rate(e["cur"])
            if rate is None:
                missing.append(t["sym"])
                continue
            if e["cur"] != "USD":
                rates[e["cur"]] = rate
            total += t["qty"] * e["price"] * rate
            day_prev += t["qty"] * e["prev"] * rate
            if t["cost"] > 0:
                basis += t["qty"] * t["cost"] * rate
                basis_value += t["qty"] * e["price"] * rate
        return Totals(total, day_prev, basis, basis_value, missing, rates)


# ---------- refreshing data ----------
def refresh_prices(r: Run) -> None:
    """Fetch prices (respecting per-ticker intervals and the back-off after failures), concurrently."""
    due = []
    for t in r.conf["tickers"]:
        sym = t["sym"]
        entry = r.entry_of(t)
        if entry and r.now - entry.get("ts", 0) < effective_interval(t, entry) - 10:
            continue
        if sym in r.fails and r.now - r.fails[sym]["ts"] < FAIL_BACKOFF:
            continue
        due.append(sym)
    for sym, res in fetch_all(fetch, due).items():
        if isinstance(res, FetchError):
            r.fails[sym] = {"ts": r.now, "err": str(res), "net": res.net}
        else:
            r.cache[sym] = res
            r.fresh.add(sym)
            r.fails.pop(sym, None)
        r.changed.add(("_fail", sym))


def fx_symbol(cur: str) -> str:
    return f"{cur}USD=X"


def refresh_fx(r: Run) -> None:
    """Fetch the USD exchange rates of the currencies that held positions are priced in (every hour)."""
    wanted = {e["cur"] for t in r.conf["tickers"] if t["qty"] > 0 and (e := r.entry_of(t))} - {"USD"}
    due = []
    for cur in sorted(wanted):
        old: dict[str, Any] = r.fx.get(cur) or {}
        if r.now - old.get("ts", 0) < FX_EVERY - 10 or r.now - old.get("fail", 0) < FAIL_BACKOFF:
            continue
        due.append(cur)
    results = fetch_all(lambda sym: fetch(sym)["price"], [fx_symbol(c) for c in due])
    for cur in due:
        res = results[fx_symbol(cur)]
        if isinstance(res, FetchError):
            r.fx[cur] = {**(r.fx.get(cur) or {}), "fail": r.now}  # keep the last known rate
        else:
            r.fx[cur] = {"rate": res, "ts": r.now}
        r.changed.add(("_fx", cur))


def refresh_hist(r: Run) -> None:
    """Fetch yearly data and dividends (every 6 hours) and collect the dividends that are new."""
    due = []
    for t in r.conf["tickers"]:
        sym = t["sym"]
        h = r.hist.get(sym)
        if h and r.now - h["ts"] < HIST_EVERY:
            continue
        if sym in r.hfails and r.now - r.hfails[sym] < HIST_BACKOFF:
            continue
        if not r.entry_of(t):
            continue
        due.append(sym)
    by_sym = {t["sym"]: t for t in r.conf["tickers"]}
    for sym, nh in fetch_all(fetch_hist, due).items():
        h = r.hist.get(sym)
        if isinstance(nh, FetchError):
            r.hfails[sym] = r.now
        else:
            if h is not None and nh["divs"]:
                old_last = max([d[0] for d in h.get("divs", [])] or [0])
                r.new_divs += [(by_sym[sym], d) for d in nh["divs"] if d[0] > old_last]
            r.hist[sym] = nh
            r.hfails.pop(sym, None)
        r.changed.update((("_hist", sym), ("_hfail", sym)))


def check_update(r: Run) -> None:
    """Look for a new plugin release (at most every 6 hours)."""
    r.upd_checked = r.now - r.upd.get("ts", 0) >= UPDATE_EVERY
    if r.upd_checked:
        r.upd["ts"] = r.now
        try:
            r.upd["tag"] = fetch_latest_tag()
        except Exception as e:  # offline or rate-limited: try again next time
            log(f"cannot check for a new release: {e!r}", verbose=True)


def send_notifications(r: Run) -> None:
    conf = r.conf

    def alert(title: str, text: str) -> None:
        notify(title, text, conf.get("sound"))

    stored = r.cache.get("_alerts")
    today = datetime.now().strftime("%Y-%m-%d")
    r.alerts = {k: v for k, v in (stored if isinstance(stored, dict) else {}).items() if v == today}
    for t in conf["tickers"]:
        e = r.entry_of(t)
        if t["sym"] not in r.fresh or not e:
            continue
        # big daily move (once per ticker and direction per day)
        if conf["alerts"] and abs(e["pct"]) >= conf["alert_pct"]:
            key = f"{t['sym']}|{'up' if e['pct'] > 0 else 'down'}"
            if key not in r.alerts:
                r.alerts[key] = today
                alert(
                    f"{t['icon']} {t['sym']} {'▲' if e['pct'] > 0 else '▼'} {abs(e['pct']):.2f}%",
                    tr(
                        "Price {price} (threshold {th}%)",
                        price=fmt_price(e["price"], e["cur"]),
                        th=f"{conf['alert_pct']:g}",
                    ),
                )
        # custom price levels (one-shot)
        left = []
        for al in t["alerts"]:
            if not al.get("dir"):  # direction not known yet: derive it from the current price
                direction = "above" if al["price"] >= e["price"] else "below"
                al["dir"] = direction
                r.resolved[(t["sym"], al["price"])] = direction
                r.conf_dirty = True
            hit = e["price"] >= al["price"] if al["dir"] == "above" else e["price"] <= al["price"]
            if hit:
                alert(
                    tr(
                        "{icon} {sym} reached {price}",
                        icon=t["icon"],
                        sym=t["sym"],
                        price=fmt_price(al["price"], e["cur"]),
                    ),
                    tr("Now {price}", price=fmt_price(e["price"], e["cur"])),
                )
                r.fired.add((t["sym"], al["price"]))
                r.conf_dirty = True
            else:
                left.append(al)
        t["alerts"] = left
    if conf["div_alerts"]:
        for t, d in r.new_divs:
            extra = tr(" · ≈ {v} on your position", v=fmt_price(d[1] * t["qty"])) if t["qty"] > 0 else ""
            alert(
                tr("{icon} {sym}: new dividend", icon=t["icon"], sym=t["sym"]),
                tr("{amt} per share{extra}", amt=fmt_price(d[1]), extra=extra),
            )


def persist(r: Run) -> None:
    """Save config and cache, merging into whatever a menu click wrote meanwhile instead of overwriting it."""
    with locked():
        if r.conf_dirty:
            disk = load_conf()
            for t in disk["tickers"]:
                t["alerts"] = [
                    {"dir": a["dir"] or r.resolved.get((t["sym"], a["price"])), "price": a["price"]}
                    for a in t["alerts"]
                    if (t["sym"], a["price"]) not in r.fired
                ]
            save_json(CONF, disk)
        merged = load_json(CACHE, {})
        if not isinstance(merged, dict):
            merged = {}
        for sym in r.fresh:
            merged[sym] = r.cache[sym]
        for sym in r.dropped:  # only what this run saw as unused: a ticker added meanwhile is not touched
            merged.pop(sym, None)
        for name, store in (("_fail", r.fails), ("_hist", r.hist), ("_hfail", r.hfails), ("_fx", r.fx)):
            target = dict_of(merged, name)
            for kind, sym in r.changed:
                if kind == name:
                    if sym in store:
                        target[sym] = store[sym]
                    else:
                        target.pop(sym, None)
        merged["_alerts"] = r.alerts
        if r.upd_checked:
            merged["_update"] = r.upd
        save_json(CACHE, merged)


# ---------- menu rendering ----------
def print_bar(r: Run, total: float) -> None:
    """The menu bar line."""
    conf = r.conf
    bar_t = [t for t in conf["tickers"] if t["bar"]]
    parts = []
    if bar_t and all(r.net_stale(t) for t in bar_t):
        parts.append(tr("⚠︎ no network"))
    else:
        for t in bar_t:
            e = r.entry_of(t)
            if not e:
                parts.append(f"{t['icon']} —")
            elif r.net_stale(t):
                parts.append(f"{t['icon']} ⚠︎")
            else:
                stale = "~" if t["sym"] in r.fails else ""
                # No dot while the exchange is closed: the move is stale, so show the bare icon.
                dot = "" if e["state"] == "closed" else ("🟢" if e["pct"] >= 0 else "🔴")
                style = conf["bar_style"]
                if not dot or style == "off":
                    head = t["icon"]
                elif style == "replace":
                    head = dot
                else:
                    head = f"{dot} {t['icon']}"
                parts.append(f"{head} {stale}{fmt_bar(e['price'], t.get('fmt'))}")
        if conf["show_total"] and total > 0:
            mark = "~" if any(r.net_stale(t) for t in conf["tickers"] if t["qty"] > 0) else ""
            parts.append(f"Σ {mark}{fmt_compact(total)}")
    print("   ".join(parts) if parts else tr("Prices"))


def print_ticker(r: Run, t: Ticker, e: Entry) -> None:
    """The dropdown block of one ticker that has price data."""
    sym, hist, now = t["sym"], r.hist, r.now
    sub = "size=12 color=" + GRAY
    link = f"href=https://finance.yahoo.com/quote/{urllib.parse.quote(sym)}"
    price, cur = e["price"], e["cur"]
    color = GREEN if e["pct"] >= 0 else RED
    arrow = "▲" if e["pct"] >= 0 else "▼"
    print(f"{t['icon']} {sym}   {fmt_price(price, cur)}   {arrow} {abs(e['pct']):.2f}% | color={color} {link}")

    h = hist.get(sym)
    if t["qty"] > 0:
        day = t["qty"] * (price - e["prev"])
        print(
            tr(
                "↳ Position: {qty} × {price} = {value}  ({day} today)",
                qty=fmt_qty(t["qty"]),
                price=fmt_price(price, cur),
                value=fmt_price(t["qty"] * price, cur),
                day=fmt_signed(day, cur),
            )
            + f" | {sub}"
        )
    if t["cost"] > 0:
        pl_pct = (price / t["cost"] - 1) * 100
        pl = fmt_pct(pl_pct)
        if t["qty"] > 0:
            pl = f"{fmt_signed(t['qty'] * (price - t['cost']), cur)} ({fmt_pct(pl_pct)})"
        print(
            tr("↳ P/L: {pl} vs. average {cost}", pl=pl, cost=fmt_price(t["cost"], cur))
            + f" | size=12 color={GREEN if pl_pct >= 0 else RED}"
        )
    if h:
        per = [
            f"{tr(name)} {fmt_pct((price / h[k] - 1) * 100)}"
            for k, name in (("w", "week"), ("m", "month"), ("y", "year"))
            if h.get(k)
        ]
        if per:
            print(f"↳ {'  ·  '.join(per)} | {sub}")
        if h.get("hi"):
            hi = max(h["hi"], price)
            print(
                tr(
                    "↳ From 52-week high: {pct} (high {hi})",
                    pct=fmt_pct((price / hi - 1) * 100),
                    hi=fmt_price(hi, cur),
                )
                + f" | {sub}"
            )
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
                line = tr(
                    "↳ Last 12 months: {total} per share, yield {y}",
                    total=fmt_price(s12, cur),
                    y=f"{s12 / price * 100:.1f}%",
                )
                if t["qty"] > 0:
                    line += tr("  ·  ≈ {inc}/year on your position", inc=fmt_price(s12 * t["qty"], cur))
                print(f"{line} | {sub}")
    label = tr(STATE_LABEL.get(e["state"], ""))
    ext = e.get("ext")
    if e["state"] in ("pre", "post") and ext:
        ch = f"{(ext - price) / price * 100:+.2f}%"
        print(tr("↳ {label}: {price} ({ch} vs. close)", label=label, price=fmt_price(ext, cur), ch=ch) + f" | {sub}")
    elif label:
        print(f"↳ {label} | {sub}")
    updated = datetime.fromtimestamp(e["ts"]).strftime("%H:%M")
    note = tr("updated {time}, every {every}", time=updated, every=interval_name(effective_interval(t, e)))
    if sym in r.fails:
        note += tr(" · error: {err}", err=r.fails[sym]["err"])
    print(f"↳ {note} | {sub}")


def print_dropdown(r: Run, totals: Totals) -> None:
    """The dropdown: one block per ticker, then the portfolio totals."""
    sub = "size=12 color=" + GRAY
    for t in r.conf["tickers"]:
        e = r.entry_of(t)
        if e:
            print_ticker(r, t, e)
        else:
            print(f"{tr('{icon} {sym}: no data', icon=t['icon'], sym=t['sym'])} | color={GRAY}")
            if t["sym"] in r.fails:
                print(f"↳ {r.fails[t['sym']]['err']} | {sub}")

    total, day_prev, basis, basis_value, missing, rates = totals
    if total > 0:
        day = total - day_prev
        pct = day / day_prev * 100 if day_prev else 0
        print("---")
        print(
            tr(
                "Σ Total: {total}   {day} ({pct}) today",
                total=f"${total:,.2f}",
                day=fmt_signed(day),
                pct=f"{pct:+.2f}%",
            )
            + f" | color={GREEN if day >= 0 else RED}"
        )
        if basis > 0:
            pl = basis_value - basis
            print(
                tr(
                    "Σ P/L: {pl} ({pct}) on positions with a buy price",
                    pl=fmt_signed(pl),
                    pct=fmt_pct(pl / basis * 100),
                )
                + f" | color={GREEN if pl >= 0 else RED}"
            )
    if rates:
        converted = ", ".join(f"1 {cur} = ${rate:.4f}" for cur, rate in sorted(rates.items()))
        print(tr("↳ Converted to USD at: {rates}", rates=converted) + f" | {sub}")
    if missing:
        if total <= 0:
            print("---")
        print(tr("↳ Not in the total, no exchange rate yet: {syms}", syms=", ".join(missing)) + f" | {sub}")


def chk(on: object) -> str:
    return " checked=true" if on else ""


def print_ticker_settings(r: Run, t: Ticker) -> None:
    """The settings submenu of one ticker."""
    sym, e = t["sym"], r.entry_of(t)
    qty = fmt_qty(t["qty"]) if t["qty"] else tr("not set")
    cur = e["cur"] if e else "USD"  # prices of a ticker are in its own currency
    cost_label = (
        tr("Average buy price: {v} …", v=fmt_price(t["cost"], cur)) if t["cost"] else tr("Average buy price: not set …")
    )
    print(f"--{t['icon']} {sym}")
    print(f"----{tr('Quantity: {v} …', v=qty)} | {act('set_qty', sym)}")
    print(f"----{cost_label} | {act('set_cost', sym)}")
    print(f"----{tr('Icon: {icon} …', icon=t['icon'])} | {act('set_icon', sym)}")
    print(f"----{tr('Show in the bar')} | {act('toggle_bar', sym)}" + chk(t["bar"]))
    mode = t.get("fmt") if t.get("fmt") in BAR_MODES else None
    # flat items (no nested submenu) so every click stays available after the menu refreshes
    base = (mode or auto_mode(e["price"])) if e else "int"
    i = BAR_MODES.index(base)

    def pv(d: Any) -> str:
        return fmt_bar(e["price"], BAR_MODES[max(0, min(len(BAR_MODES) - 1, i + d))]) if e else "—"

    print(f"----{tr('◀ Fewer digits: {v}', v=pv(-1))} | {act('bar_fmt', sym, -1)}")
    print(f"----{tr('▶ More digits: {v}', v=pv(1))} | {act('bar_fmt', sym, 1)}")
    print(
        f"----{tr('Bar price: auto ({v})', v=fmt_bar(e['price']) if e else '—')} | {act('bar_fmt', sym, 'auto')}"
        + chk(mode is None)
    )
    print("----" + tr("Price alerts"))
    for n, al in enumerate(t["alerts"]):
        print(f"------{tr('Remove level {price}', price=fmt_price(al['price'], cur))} | {act('del_alert', sym, n)}")
    print(f"------{tr('Add level …')} | {act('add_alert', sym)}")
    print("----" + tr("Refresh interval"))
    print(
        f"------{tr('Auto (crypto — 1 min, stocks/ETFs — 1 hour)')} | {act('set_interval', sym, 'auto')}"
        + chk(not t.get("interval"))
    )
    for secs in INTERVALS:
        print(
            f"------{tr('Every {name}', name=interval_name(secs))} | {act('set_interval', sym, secs)}"
            + chk(t.get("interval") == secs)
        )
    print(f"----{tr('Change ticker …')} | {act('change', sym)}")
    print(f"----{tr('Remove from list')} | {act('remove', sym)}")


def print_settings(r: Run) -> None:
    """The update button and the ⚙︎ Settings submenu."""
    conf = r.conf
    if r.has_update:
        print(f"{tr('⬆ Update to {v} …', v=r.new_tag)} | {act('update')} color={GREEN}")
    # the parent item gets an explicit no-op action so SwiftBar always renders it as enabled
    print(f"{tr('⚙︎ Settings')} | bash=/usr/bin/true terminal=false")
    print("--" + tr("Up/down indicator in the bar"))
    for key, name in (
        ("dot", "🟢 Ⓠ 49.0 — dot before the icon"),
        ("replace", "🟢 49.0 — dot instead of the icon"),
        ("off", "Ⓠ 49.0 — no indicator"),
    ):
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
    print("--🌐 Language")  # always English, so it is findable in any UI language
    names = (
        ("auto", tr("Auto (system)")),
        ("en", "English"),
        ("ru", "Русский"),
        ("sr", "Srpski (latinica)"),
        ("ro", "Română"),
    )
    for key, name in names:
        print(f"----{name} | {act('set_lang', key)}" + chk(conf.get("lang", "auto") == key))
    print("-----")
    for t in conf["tickers"]:
        print_ticker_settings(r, t)
    print("-----")
    print(f"--{tr('Add ticker …')} | {act('add')}")
    print(f"--{tr('Export settings …')} | {act('export_conf')}")
    print(f"--{tr('Import settings …')} | {act('import_conf')}")
    print(f"--{tr('Refresh now')} | {act('refresh_now')}")
    print(f"--{tr('Version {v}', v=__version__)} | href=https://github.com/{REPO}/releases")


def render() -> None:
    r = Run()
    refresh_prices(r)
    refresh_fx(r)
    refresh_hist(r)
    check_update(r)
    send_notifications(r)
    persist(r)
    totals = r.totals()
    print_bar(r, totals.total)
    print("---")
    print_dropdown(r, totals)
    print("---")
    print_settings(r)


if __name__ == "__main__":
    try:
        if len(sys.argv) > 1:
            handle(sys.argv[1:])
        else:
            render()
    except Exception as e:
        log(f"crashed: {e!r}", exc=True)
        raise
