# Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.

"""
Information from the internet
=============================

    Part 1  shared functions   safe downloading and small cache files
    Part 2  weather            /weather
    Part 3  news               /news
    Part 4  Wikipedia          /wiki
    Part 5  web search         /web

Only the city, the topic or the search words are sent. Notes, files and the conversation
never are. All services are free and need no key.
"""

import html
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
import urllib3                     # installed together with requests

from jarvis import spelling


# ##############################################################################
# PART 1: SHARED FUNCTIONS
# ##############################################################################
# All other parts use these functions to download data safely and to keep a small cache
# file. The cache allows an older answer to be shown when the internet
# is not available, and it avoids asking a free service the same thing again.


TIMEOUT = (15, 15)                 # seconds to connect, and to wait for data
MAX_DOWNLOAD_SECONDS = 30
MAX_DOWNLOAD_BYTES = 5_000_000
MAX_SAVED_ENTRIES = 30
# Used when a service does not need to know who we are.
NEUTRAL_USER_AGENT = "personal-desktop-reader/1.0"


class OnlineError(Exception):
    """A problem whose message can be shown directly to the user."""


def download(service, url, parameters=None, user_agent=NEUTRAL_USER_AGENT):
    """Download data as bytes. `service` is the name used in error messages."""
    try:
        with requests.Session() as session:
            session.trust_env = False                  # ignore system proxies
            session.headers["User-Agent"] = user_agent
            with session.get(url, params=parameters, timeout=TIMEOUT, stream=True) as response:
                if response.status_code != 200:
                    raise OnlineError(f"The {service} returned error {response.status_code}. "
                                      "Please try again later.")
                # read1 returns as soon as some data arrives, so that a huge or
                # endless download can be stopped.
                deadline = time.monotonic() + MAX_DOWNLOAD_SECONDS
                data = b""
                while part := response.raw.read1(65536, decode_content=True):
                    data += part
                    if len(data) > MAX_DOWNLOAD_BYTES or time.monotonic() > deadline:
                        raise OnlineError(f"The {service} sent too much data or was too slow.")
                return data
    except (requests.exceptions.Timeout, urllib3.exceptions.TimeoutError):
        raise OnlineError(f"The {service} did not answer in time. "
                          "The internet connection may be slow or offline.") from None
    except (requests.exceptions.ConnectionError, urllib3.exceptions.HTTPError):
        raise OnlineError(f"I cannot reach the {service}. "
                          "Please check the internet connection.") from None
    except requests.exceptions.RequestException:
        raise unreadable(service) from None


def unreadable(service):
    """The error for data that is not in the expected form."""
    return OnlineError(f"The {service} sent data that could not be read.")


def plain_line(text):
    """Turn text from the internet into one line without our own formatting characters."""
    text = text.replace("[", "(").replace("]", ")").replace("*", "").replace("`", "'")
    text = "".join(letter if letter.isprintable() else " " for letter in text)
    return " ".join(text.split())


# ===== CACHE FILES ===========================================================
# A cache can always be downloaded again, so a damaged file is simply replaced.

def load_cache(path, sections):
    """Read a cache file with the given sections. Without a usable file, start empty."""
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
        if all(isinstance(cache[section], dict) for section in sections):
            return cache
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return {section: {} for section in sections}


def save_cache(path, cache):
    """Save the newest entries of each section. If this fails, the answer still works."""
    for section in cache:
        cache[section] = dict(list(cache[section].items())[-MAX_SAVED_ENTRIES:])
    temporary_path = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path.write_text(json.dumps(cache), encoding="utf-8")
        os.replace(temporary_path, path)
    except OSError:
        pass


# ##############################################################################
# PART 2: WEATHER
# ##############################################################################
# describe_weather("Lahore", cache_path) returns the weather as text for the chat.
#
#     1. Open-Meteo finds the coordinates of the city.
#     2. MET Norway gives the forecast for those coordinates.
#
# Both services are free and need no API key. Only the city name and its
# coordinates are sent. This part does not use the interface, and it must be
# called from a background thread because the internet can be slow.
#
# MET Norway's rules (https://api.met.no/doc/TermsOfService) ask us to say who we
# are, to credit them, and not to repeat a request within 3 hours. That is why
# forecasts are saved in a small cache file.


# ===== SETTINGS ==============================================================

CITY_SEARCH_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.met.no/weatherapi/locationforecast/2.0/complete"
# MET Norway blocks programs that do not give a way to contact their owner.
WEATHER_USER_AGENT = "JarvisAssistant/1.0 https://github.com/piztherizz"

WEATHER_REUSE_SECONDS = 3 * 60 * 60        # use a saved forecast again for 3 hours
WEATHER_MAX_OFFLINE_SECONDS = 24 * 60 * 60       # oldest forecast shown without internet
MAX_CITY_LENGTH = 100
DAYS_SHOWN = 7
# The city search does not correct mistakes: for "karchi" it finds a village in Nigeria. So
# almost correct names of these cities are corrected. "Karchi, Nigeria" stays as it is.
WELL_KNOWN_CITIES = (
    "islamabad lahore karachi rawalpindi peshawar multan faisalabad quetta hyderabad gujranwala "
    "sialkot bahawalpur sargodha abbottabad murree gilgit swat skardu sukkur larkana mardan "
    "mirpur muzaffarabad gwadar sahiwal sheikhupura chitral hunza london paris dubai mecca "
    "madina medina riyadh jeddah doha istanbul delhi mumbai kabul dhaka tokyo beijing toronto "
    "sydney melbourne moscow berlin chicago singapore").split() + ["new york", "los angeles"]
LARGE_CITY = 100_000               # population needed to be mentioned as another match


# ===== MAIN FUNCTION =========================================================

def describe_weather(city_name, cache_path):
    """Return the current weather and the 7-day forecast for a city as text."""
    city_name = " ".join(city_name.split())
    if not city_name:
        return "Tell me which city. Example: /weather Lahore"
    if len(city_name) > MAX_CITY_LENGTH:
        raise OnlineError("That city name is too long.")
    if re.search(r"[^\u0000-\u024F]", city_name):
        # The city search finds wrong places for names in Urdu or Arabic script.
        raise OnlineError("Please write the city name in English letters, for example: Lahore")

    if city_name.lower() not in WELL_KNOWN_CITIES:
        corrected = spelling.closest(city_name, WELL_KNOWN_CITIES)
        city_name = corrected.title() if corrected else city_name

    cache = load_cache(cache_path, ("cities", "forecasts"))
    city = cache["cities"].get(city_name.lower())
    if city is None:
        city = find_city(city_name)
        cache["cities"][city_name.lower()] = city
        save_cache(cache_path, cache)

    place = f"{city['latitude']},{city['longitude']}"
    forecast = cache["forecasts"].get(place)
    age = time.time() - forecast["retrieved"] if forecast else None
    if forecast and 0 <= age < WEATHER_REUSE_SECONDS:
        return format_weather(city, forecast)

    try:
        new_forecast = {"retrieved": time.time(), "steps": get_forecast(city)}
    except OnlineError as error:
        if forecast and 0 <= age < WEATHER_MAX_OFFLINE_SECONDS:
            return format_weather(city, forecast, f"{error}\nThis is an older, saved forecast.")
        raise
    cache["forecasts"][place] = new_forecast
    save_cache(cache_path, cache)
    return format_weather(city, new_forecast)


# ===== INTERNET ==============================================================

def fetch_json(service, url, parameters, user_agent):
    """Download JSON data."""
    data = download(service, url, parameters, user_agent)
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise unreadable(service) from None


def find_city(city_name):
    """Find the coordinates of a city. The first match is normally the best known one."""
    data = fetch_json("city search", CITY_SEARCH_URL,
                      {"name": city_name, "count": 5, "language": "en"}, NEUTRAL_USER_AGENT)
    try:
        matches = data.get("results") or []
        if not matches:
            raise OnlineError(f"I could not find '{city_name}'. Please check the spelling, "
                               "or add the country: /weather Hyderabad, Pakistan")
        best = matches[0]
        city = {
            "name": describe_place(best),
            "latitude": round(best["latitude"], 4),      # MET Norway allows 4 decimals
            "longitude": round(best["longitude"], 4),
            "timezone": best.get("timezone") or "",
            "others": [],
        }
        for match in matches[1:]:
            in_other_country = match.get("country") != best.get("country")
            if in_other_country and (match.get("population") or 0) >= LARGE_CITY:
                city["others"].append(describe_place(match))
        return city
    except (KeyError, TypeError, AttributeError):
        raise unreadable("city search") from None


def describe_place(match):
    """Turn a search result into "Lahore, Punjab, Pakistan"."""
    parts = [match["name"]]
    for part in (match.get("admin1"), match.get("country")):
        if part and part not in parts:
            parts.append(part)
    return ", ".join(parts)


def get_forecast(city):
    """Download the forecast and keep only what we need.

    The result is a list of steps. A step covers 1 hour in the first days and
    6 hours after that.
    """
    data = fetch_json("weather service", FORECAST_URL,
                      {"lat": city["latitude"], "lon": city["longitude"]}, WEATHER_USER_AGENT)
    steps = []
    try:
        for entry in data["properties"]["timeseries"]:
            now = entry["data"]["instant"]["details"]
            period = entry["data"].get("next_1_hours") or entry["data"].get("next_6_hours")
            if not period:
                continue                               # the last entry has no period
            details = period.get("details", {})
            temperature = now["air_temperature"]
            steps.append({
                "time": datetime.fromisoformat(entry["time"]).timestamp(),
                "temperature": temperature,
                "lowest": details.get("air_temperature_min", temperature),
                "highest": details.get("air_temperature_max", temperature),
                "humidity": now["relative_humidity"],
                "wind": now["wind_speed"] * 3.6,       # metres per second to km/h
                "rain": details.get("precipitation_amount", 0),
                "sky": describe_sky(period["summary"]["symbol_code"]),
            })
    except (KeyError, TypeError, ValueError, AttributeError):
        steps = []
    if not steps:
        raise unreadable("weather service")
    return steps


# ===== TURNING DATA INTO TEXT ================================================

def describe_sky(symbol_code):
    """Turn a code such as "lightrainshowers_day" into "light rain showers"."""
    code = symbol_code.split("_")[0]
    simple_codes = {"clearsky": "clear sky", "fair": "mostly clear",
                    "partlycloudy": "partly cloudy", "cloudy": "cloudy", "fog": "fog"}
    if code in simple_codes:
        return simple_codes[code]
    words = []
    for part in ("light", "heavy", "rain", "sleet", "snow", "showers"):
        if part in code:
            words.append(part)
    text = " ".join(words) or code
    return text + " and thunder" if "thunder" in code else text


def format_weather(city, forecast, warning=""):
    """Write the message for the chat. The chat understands **bold** and "- " lists."""
    try:
        timezone = ZoneInfo(city["timezone"])
    except (ZoneInfoNotFoundError, ValueError):
        timezone = None                                # the time zone of this computer

    # The current step is the last one that has already started.
    steps = forecast["steps"]
    started_steps = [step for step in steps if step["time"] <= time.time()]
    current = started_steps[-1] if started_steps else steps[0]

    # Group the current and all later steps by date, in the city's own time.
    days = {}
    for step in steps[steps.index(current):]:
        local_time = datetime.fromtimestamp(step["time"], timezone)
        days.setdefault(local_time.date(), []).append((local_time, step))

    lines = []
    if warning:
        lines += [warning, ""]
    lines += [f"**{city['name']}**",
              f"Now: {current['temperature']:.1f}°C, {current['sky']}",
              f"Humidity {current['humidity']:.0f}%, wind {current['wind']:.0f} km/h",
              "",
              "**Next 7 days**"]
    today = datetime.now(timezone).date()
    for date, day in list(days.items())[:DAYS_SHOWN]:
        lowest = round(min(step["lowest"] for _, step in day))
        highest = round(max(step["highest"] for _, step in day))
        rain = sum(step["rain"] for _, step in day)
        # The sky around noon describes the day best.
        _, noon_step = min(day, key=lambda item: abs(item[0].hour - 12))
        label = "Rest of today" if date == today else f"{date:%a} {date.day} {date:%b}"
        rain_text = f", rain {rain:.1f} mm" if rain >= 0.1 else ""
        lines.append(f"- {label}: {lowest} to {highest}°C, {noon_step['sky']}{rain_text}")

    lines.append("")
    if city["others"]:
        lines.append(f"Not this place? I also found: {'; '.join(city['others'])}. "
                     "Add the country after a comma.")
    retrieved = datetime.fromtimestamp(forecast["retrieved"])
    lines.append(f"Data from MET Norway, retrieved {retrieved.day} {retrieved:%b %H:%M}. "
                 "City search: Open-Meteo, GeoNames.")
    return "\n".join(lines)


# ##############################################################################
# PART 3: NEWS
# ##############################################################################
# describe_news("sports", cache_path) returns the latest headlines as text.
#
# RSS feeds are public lists of headlines that news websites publish in XML. We
# only show the headline, the source, the time and a link to the full article.
#
#     /news               Pakistan
#     /news technology    one of the CATEGORIES below
#     /news Babar Azam    anything else is searched with Google News
#
# Google allows its feed for personal, non-commercial use in a personal feed
# reader only. A search sends the topic to Google. Headlines are written by others,
# so they are treated as plain text and are never given to the AI model.


# ===== SETTINGS ==============================================================

# Each category has a first choice, and a second one in case the first fails.
CATEGORIES = {
    "pakistan": (("Dawn", "https://www.dawn.com/feeds/pakistan"),
                 ("Express Tribune", "https://tribune.com.pk/feed/pakistan")),
    "world": (("BBC News", "https://feeds.bbci.co.uk/news/world/rss.xml"),
              ("The Guardian", "https://www.theguardian.com/world/rss")),
    "technology": (("BBC News", "https://feeds.bbci.co.uk/news/technology/rss.xml"),
                   ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/index")),
    "ai": (("The Guardian", "https://www.theguardian.com/technology/artificialintelligenceai/rss"),
           ("Ars Technica", "https://arstechnica.com/ai/feed/")),
    "sports": (("ESPNcricinfo", "https://www.espncricinfo.com/rss/content/story/feeds/0.xml"),
               ("BBC Sport", "https://feeds.bbci.co.uk/sport/rss.xml")),
    "business": (("Dawn", "https://www.dawn.com/feeds/business"),
                 ("BBC News", "https://feeds.bbci.co.uk/news/business/rss.xml")),
}
OTHER_NAMES = {"": "pakistan", "pak": "pakistan", "international": "world", "tech": "technology",
               "artificial intelligence": "ai", "sport": "sports", "cricket": "sports",
               "pakistani": "pakistan", "duniya": "world", "khel": "sports", "karobar": "business"}
NEWS_SEARCH_URL = "https://news.google.com/rss/search"

HEADLINES_SHOWN = 8
NEWS_MAX_TOPIC_LENGTH = 100
MAX_HEADLINE_LENGTH = 200
MAX_NEWS_AGE = 14 * 24 * 60 * 60   # some feeds are no longer updated, so ignore old news
NEWS_REUSE_SECONDS = 10 * 60
NEWS_MAX_OFFLINE_SECONDS = 24 * 60 * 60       # oldest list shown without internet


# ===== MAIN FUNCTION =========================================================

def describe_news(topic, cache_path):
    """Return the latest headlines about a topic as text for the chat."""
    topic = " ".join(topic.split())
    if len(topic) > NEWS_MAX_TOPIC_LENGTH:
        raise OnlineError("That news topic is too long.")
    key = topic.lower()
    if key not in spelling.REAL_WORDS:                 # "tecnology" means "technology"
        key = spelling.closest(key, [*CATEGORIES, *OTHER_NAMES]) or key
    key = OTHER_NAMES.get(key, key)
    title = "AI" if key == "ai" else key.capitalize() if key in CATEGORIES else f"'{topic}'"

    cache = load_cache(cache_path, ("news",))
    saved = cache["news"].get(key)
    age = time.time() - saved["retrieved"] if saved else None
    if saved and 0 <= age < NEWS_REUSE_SECONDS:
        return format_news(title, saved)

    try:
        headlines = get_category(key) if key in CATEGORIES else find_headlines(topic)
    except OnlineError as error:
        if saved and 0 <= age < NEWS_MAX_OFFLINE_SECONDS:
            return format_news(title, saved, f"{error}\nThese are older, saved headlines.")
        raise
    news = {"retrieved": time.time(), "headlines": headlines}
    cache["news"][key] = news
    save_cache(cache_path, cache)
    return format_news(title, news)


def get_category(category):
    """Read the first feed of a category that works."""
    problem = None
    for source, url in CATEGORIES[category]:
        try:
            headlines = read_feed(download("news service", url), source)
        except OnlineError as error:
            problem = problem or error
            continue
        if headlines:
            headlines.sort(key=lambda headline: headline["time"], reverse=True)
            return headlines[:HEADLINES_SHOWN]
    raise problem or OnlineError("The news feeds have no recent headlines at the moment.")


def find_headlines(topic):
    """Search Google News. The results stay in Google's order, best match first."""
    parameters = {"q": f"{topic} when:14d", "hl": "en-PK", "gl": "PK", "ceid": "PK:en"}
    headlines = read_feed(download("news search", NEWS_SEARCH_URL, parameters), "Google News")
    if not headlines:
        raise OnlineError(f"I found no recent news about '{topic}'.")
    return headlines[:HEADLINES_SHOWN]


# ===== READING A FEED ========================================================

def read_feed(data, default_source):
    """Turn RSS data into a list of recent headlines."""
    # Normal feeds never define their own entities, but harmful XML files do.
    if b"<!ENTITY" in data:
        raise unreadable("news service")
    try:
        items = list(ElementTree.fromstring(data).iter("item"))
    except (ElementTree.ParseError, ValueError, LookupError):
        raise unreadable("news service") from None

    headlines = []
    for item in items:
        source = clean_text(item.findtext("source")) or default_source
        # Google adds the source to the headline: "Headline - Dawn"
        text = clean_text(item.findtext("title")).removesuffix(f" - {source}")
        link = (item.findtext("link") or "").strip()
        published = read_time(item.findtext("pubDate"))
        is_recent = published and time.time() - published < MAX_NEWS_AGE
        # Only secure web links, without characters that would break our own format.
        if text and is_recent and re.fullmatch(r"https://[^\s()<>\"\\]+", link):
            headlines.append({"text": text, "link": link, "source": source, "time": published})
    return headlines


def clean_text(text):
    """Turn text from a website into one plain line without any formatting."""
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]*>", "", text)                # HTML tags
    text = plain_line(text)
    if len(text) > MAX_HEADLINE_LENGTH:
        text = text[:MAX_HEADLINE_LENGTH].rstrip() + "…"
    return text


def read_time(text):
    """Turn a date such as "Sun, 27 Dec 2026 17:33:00 +0500" into a timestamp."""
    try:
        published = parsedate_to_datetime((text or "").strip())
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        return published.timestamp()
    except (TypeError, ValueError, IndexError, OverflowError, OSError):
        return None


# ===== TURNING DATA INTO TEXT ================================================

def format_news(title, news, warning=""):
    """Write the message for the chat. The chat shows [text](link) as a clickable link."""
    lines = []
    if warning:
        lines += [warning, ""]
    lines += [f"**News: {title}**"]
    for headline in news["headlines"]:
        lines.append(f"- [{headline['text']}]({headline['link']})  "
                     f"{headline['source']}, {describe_time(headline['time'])}")
    lines += ["",
              f"Click a headline to open it in your browser. "
              f"Retrieved {describe_time(news['retrieved'])}.",
              f"Other news: /news {', '.join(CATEGORIES)}, or any topic."]
    return "\n".join(lines)


def describe_time(timestamp):
    """Write a time such as "27 Dec 17:33", in the time zone of this computer."""
    moment = datetime.fromtimestamp(timestamp)
    return f"{moment.day} {moment:%b %H:%M}"


# ##############################################################################
# PART 4: WIKIPEDIA
# ##############################################################################
# describe_topic("Allama Iqbal", cache_path) returns a short summary as text.
#
# One request searches Wikipedia and also returns the introductions of the best
# matches. Only the topic is sent.
#
# Wikipedia is free and needs no API key. Its text has the licence CC BY-SA 4.0,
# so every summary names the source, links to the article and says that it was
# shortened. The text is written by volunteers and is never given to the AI model.


# ===== SETTINGS ==============================================================

WIKI_SEARCH_URL = "https://en.wikipedia.org/w/api.php"
# Wikipedia asks every program to say what it is.
WIKI_USER_AGENT = "JarvisAssistant/1.0 (personal desktop assistant)"

ARTICLES_FOUND = 6
WIKI_MAX_TOPIC_LENGTH = 100
MAX_SUMMARY_LENGTH = 700
OTHER_ARTICLES_SHOWN = 3
RETRY_AFTER_SECONDS = (2, 4)       # waiting times when Wikipedia is busy
WIKI_REUSE_SECONDS = 24 * 60 * 60
WIKI_MAX_OFFLINE_SECONDS = 30 * 24 * 60 * 60  # articles change slowly


# ===== MAIN FUNCTION =========================================================

def describe_topic(topic, cache_path):
    """Return a short Wikipedia summary, or a list of articles to choose from."""
    topic = " ".join(topic.split())
    if not topic:
        return "Tell me the topic. Example: /wiki Allama Iqbal"
    if len(topic) > WIKI_MAX_TOPIC_LENGTH:
        raise OnlineError("That topic is too long.")
    if re.search(r"[\u0600-\u06FF]", topic):
        # Tkinter cannot show longer Urdu text correctly: it breaks words at the line end.
        raise OnlineError("Please write the topic in English letters, for example: Allama Iqbal")

    key = topic.lower()
    cache = load_cache(cache_path, ("topics",))
    saved = cache["topics"].get(key)
    age = time.time() - saved["retrieved"] if saved else None
    if saved and 0 <= age < WIKI_REUSE_SECONDS:
        return format_answer(topic, saved["articles"])

    try:
        articles = find_articles(topic) or find_articles(correct_topic(topic))
    except OnlineError as error:
        if saved and 0 <= age < WIKI_MAX_OFFLINE_SECONDS:
            return f"{error}\nThis is an older, saved answer.\n\n" \
                   + format_answer(topic, saved["articles"])
        raise
    if not articles:
        raise OnlineError(f"I found no Wikipedia article about '{topic}'.")
    cache["topics"][key] = {"retrieved": time.time(), "articles": articles}
    save_cache(cache_path, cache)
    return format_answer(topic, articles)


# ===== SEARCHING =============================================================

def find_articles(topic):
    """Return the best matching articles, best match first."""
    parameters = {
        "action": "query", "format": "json", "formatversion": 2, "redirects": 1,
        "generator": "search", "gsrsearch": topic, "gsrlimit": ARTICLES_FOUND,
        # The introduction as plain text, the address, and whether it is a list of meanings.
        "prop": "extracts|info|pageprops", "exintro": 1, "explaintext": 1, "exlimit": "max",
        "inprop": "url", "ppprop": "disambiguation",
    }
    for seconds_to_wait in (*RETRY_AFTER_SECONDS, None):
        data = download("Wikipedia service", WIKI_SEARCH_URL, parameters, WIKI_USER_AGENT)
        try:
            data = json.loads(data)
            if "error" not in data:
                pages = data.get("query", {}).get("pages", [])
                pages.sort(key=lambda page: page["index"])
                return [read_article(page) for page in pages]
            code = plain_line(str(data["error"]["code"]))[:50]
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise unreadable("Wikipedia service") from None
        # Wikipedia's search is sometimes too busy for a moment, so try again.
        if "too-busy" not in code or seconds_to_wait is None:
            raise OnlineError(f"The Wikipedia service could not answer ({code}). "
                              "Please try again in a minute.")
        time.sleep(seconds_to_wait)


def correct_topic(topic):
    """Ask Wikipedia which spelling was probably meant: "Allma Iqbal" gives "allama iqbal"."""
    parameters = {"action": "query", "format": "json", "formatversion": 2, "list": "search",
                  "srsearch": topic, "srlimit": 1, "srinfo": "suggestion|rewrittenquery",
                  "srenablerewrites": 1}
    data = download("Wikipedia service", WIKI_SEARCH_URL, parameters, WIKI_USER_AGENT)
    try:
        info = json.loads(data).get("query", {}).get("searchinfo", {})
        suggestion = info.get("suggestion") or info.get("rewrittenquery") or topic
        return plain_line(str(suggestion))[:WIKI_MAX_TOPIC_LENGTH]
    except (ValueError, TypeError, AttributeError, RecursionError):
        return topic


def read_article(page):
    """Keep only what we need from one search result."""
    link = page["fullurl"].replace("(", "%28").replace(")", "%29")
    if not re.fullmatch(r"https://en\.wikipedia\.org/[^\s<>\"\\]+", link):
        raise ValueError("unexpected address")
    return {"title": plain_line(page["title"]), "link": link,
            "summary": shorten_summary(page.get("extract") or ""),
            "is_list_of_meanings": "disambiguation" in page.get("pageprops", {})}


def shorten_summary(text):
    """Keep the first paragraphs, and stop at the end of a sentence."""
    text = text.replace("(; ", "(").replace("(, ", "(")        # left over from pronunciations
    summary = ""
    for paragraph in text.split("\n"):
        paragraph = plain_line(paragraph)
        if not paragraph:
            continue
        space_left = MAX_SUMMARY_LENGTH - len(summary)
        if len(paragraph) <= space_left:
            summary += paragraph + "\n\n"
            continue
        if not summary:
            part = paragraph[:space_left]
            # The last full stop that is followed by a space.
            sentence_ends = [match.end() for match in re.finditer(r"[.!?](?= )", part)]
            summary = part[:sentence_ends[-1]] if sentence_ends else part.rstrip() + "…"
        break
    return summary.strip()


# ===== TURNING DATA INTO TEXT ================================================

def format_answer(topic, articles):
    """Write the message for the chat. The chat shows [text](link) as a clickable link."""
    # "Python" finds "Monty Python" first, so an article with exactly this title wins.
    same_title = [article for article in articles if article["title"].lower() == topic.lower()]
    article = (same_title or articles)[0]
    others = [other for other in articles
              if other is not article and not other["is_list_of_meanings"]]
    others = others[:OTHER_ARTICLES_SHOWN]

    if article["is_list_of_meanings"] and others:
        lines = [f"**'{plain_line(topic)}' can mean several things**"]
        lines += [f"- [{other['title']}]({other['link']})" for other in others]
        lines += ["", f"For a summary, type the full name, for example: /wiki {others[0]['title']}"]
        return "\n".join(lines)

    lines = [f"**{article['title']}**", article["summary"] or "This article has no summary.", "",
             f"[Open the full article]({article['link']})  "
             "Source: Wikipedia, shortened, CC BY-SA 4.0"]
    if others:
        lines += ["", "Similar articles: " + ", ".join(other["title"] for other in others)]
    return "\n".join(lines)


# ##############################################################################
# PART 5: WEB SEARCH
# ##############################################################################
#     /web black holes        searches the internet and shows numbered results
#     /open 2                 opens result number 2 in the browser
#
# No free service without a key searches the whole web, so three open sources are asked at
# the same time: Wikipedia, Google News, and Stack Overflow for questions about programming.
# Only the search words are sent. The results are shown as plain text with their addresses,
# and are never given to the AI model, so a website cannot give it instructions.


# ===== SETTINGS ==============================================================

RESULTS_PER_SOURCE = 3
MAX_QUERY_LENGTH = 100
MAX_TEXT_LENGTH = 180
STACK_OVERFLOW_URL = "https://api.stackexchange.com/2.3/search/advanced"
PROGRAMMING_WORDS = set(
    "python java javascript html css sql php c++ c# code coding program programming function "
    "error exception install library module numpy pandas tkinter opencv tensorflow pytorch git "
    "github api json excel vba matlab arduino linux compiler algorithm loop array string "
    "database flask django react node script regex pip conda vscode".split())


# ===== SEARCHING =============================================================

def search_web(query):
    """Ask all sources. Returns (list of (source, results), list of problems).

    A result is (title, address, description).
    """
    sources = [("Wikipedia", search_wikipedia), ("News", search_news)]
    if PROGRAMMING_WORDS & set(re.findall(r"[\w+#]+", query.lower())):
        sources.insert(0, ("Stack Overflow", search_stack_overflow))
    found, problems = [], []
    with ThreadPoolExecutor() as workers:
        tasks = [(name, workers.submit(function, query)) for name, function in sources]
        for name, task in tasks:
            try:
                results = task.result()[:RESULTS_PER_SOURCE]
                if results:
                    found.append((name, results))
            except OnlineError as error:
                problems.append(str(error))
    if not found and len(problems) == len(sources):
        raise OnlineError(problems[0])
    return found, problems


def search_wikipedia(query):
    """Articles about the query, with the start of their text."""
    return [(article["title"], article["link"], shorten_description(article["summary"]))
            for article in find_articles(query) if not article["is_list_of_meanings"]]


def search_news(query):
    """Recent articles, with the newspaper and the time."""
    return [(headline["text"], headline["link"],
             f"{headline['source']}, {describe_time(headline['time'])}")
            for headline in find_headlines(query)]


def search_stack_overflow(query):
    """Answered questions about programming."""
    data = download("Stack Overflow service", STACK_OVERFLOW_URL, {
        "order": "desc", "sort": "relevance", "q": query, "answers": 1,
        "site": "stackoverflow", "pagesize": RESULTS_PER_SOURCE})
    try:
        results = []
        for item in json.loads(data)["items"]:
            address = item["link"]
            if not re.fullmatch(r"https://stackoverflow\.com/[^\s<>\"\\()]+", address):
                continue
            count = int(item["answer_count"])
            results.append((plain_line(html.unescape(item["title"])), address,
                            f"{count} answer{'' if count == 1 else 's'}"))
        return results
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise unreadable("Stack Overflow service") from None


def shorten_description(text):
    """The start of a text, up to the end of a word."""
    text = " ".join(text.split())
    if len(text) <= MAX_TEXT_LENGTH:
        return text
    return text[:MAX_TEXT_LENGTH].rsplit(" ", 1)[0] + "…"


# ===== TURNING RESULTS INTO TEXT =============================================

def format_results(query, found, problems):
    """Write the message for the chat. Returns it with the addresses, in the same order."""
    now = datetime.now()
    lines = [f"**Web results for '{plain_line(query)}'**",
             f"Retrieved {now.day} {now:%B %Y at %H:%M}"]
    addresses = []
    for source, results in found:
        licence = "  (text: CC BY-SA 4.0, shortened)" if source == "Wikipedia" else ""
        lines += ["", f"**{source}**{licence}"]
        for title, address, description in results:
            addresses.append(address)
            lines.append(f"{len(addresses)}. [{title}]({address})")
            lines.append(f"     {description}" if source == "News" else
                         f"     {address}\n     {description}")
    lines += ["", *problems] if problems else []
    lines += ["", f"To open one: open 1. For all results of Google: /search {query}"]
    return "\n".join(lines), addresses


# ===== UNDERSTANDING NORMAL REQUESTS =========================================

ONLINE = r"(?:online|on the (?:internet|web)|on internet)"
REQUESTS = (
    r"(?:search|look|browse) (?:the )?(?:web|internet|online) (?:for )?(?P<query>.+)",
    rf"(?:search|look|find)(?: for| up)? (?P<query>.+?) {ONLINE}",
    rf"(?:search|look|find) {ONLINE} (?:for )?(?P<query>.+)",
    r"(?:web search|look up|search for|search) (?:for )?(?P<query>.+)",
    r"(?:internet|online|net|web) (?:par|per|pe|pr) (?P<query>.+?) "
    r"(?:dhoondo|dhundo|search karo|talash karo|dekho)",
    r"(?P<query>.+?) (?:online|internet par|net par) (?:dhoondo|dhundo|search karo|talash karo)",
)


def command_from_request(text):
    """Turn "search the web for black holes" into a command, or None."""
    text = " ".join(text.split()).strip(" .!?")
    if re.search(r"\b(?:wikipedia|wiki|youtube)\b", text, flags=re.IGNORECASE):
        return None                            # these have commands of their own
    for pattern in REQUESTS:
        match = re.fullmatch(pattern, text, flags=re.IGNORECASE)
        # "search my notes" is private and must not go to the internet.
        if match and not re.match(r"(?:my|our|in|this|the following)\b", match["query"],
                                  flags=re.IGNORECASE):
            return f"/web {match['query']}"
    return None
