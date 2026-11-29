"""Select credited Wikimedia Commons illustrations for the current edition."""

from hashlib import sha256
from html import unescape
import json
import re
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


PHOTO_VERSION = 5
MAX_SEARCHES_PER_BATCH = 6
NAME = re.compile(r"\b[^\W\d_]+(?:[-’'][^\W\d_]+)*")
NAME_IGNORE = {"Premier League", "Bajnokok Ligája", "Tour de France", "Super Bowl",
               "Davis Kupa", "Formula", "Los Angeles", "New York", "San Francisco"}
# Common short or inflected forms in Hungarian headlines, and Commons names.
ENTITY_ALIASES = {
    "Dominik Szoboszlai": ("Szoboszlai Dominik", "Szoboszlai"),
    "Benjamin Netanyahu": ("Benjámin Netanjahu", "Netanjahu"),
    "Gadi Eisenkot": ("Gadi Ejzenkot", "Ejzenkot", "Eizenkot"),
    "Vladimir Putin": ("Vlagyimir Putyin", "Putyin"),
    "Volodymyr Zelenskyy": ("Volodimir Zelenszkij", "Zelenszkij"),
    "Donald Trump": ("Trump",),
    "Viktor Orbán": ("Orbán Viktor",),
    "Péter Magyar": ("Magyar Péter",),
    "Ursula von der Leyen": ("Von der Leyen",),
    "Bjørn Lomborg": ("Bjorn Lomborg",),
    "Liverpool FC": ("Liverpool Football Club", "Liverpool F.C.", "Liverpool", "Liverpooli"),
    "Everton FC": ("Everton Football Club", "Everton"),
    "Arsenal FC": ("Arsenal Football Club", "Arsenal F.C.", "Arsenal"),
    "Manchester City FC": ("Manchester City", "Man City"),
    "Manchester United FC": ("Manchester United", "Man United"),
    "FC Bayern München": ("Bayern München", "Bayern Munich", "Bayern"),
    "Chelsea FC": ("Chelsea F.C.", "Chelsea"),
    "Tottenham Hotspur": ("Tottenham",),
    "FC Barcelona": ("Barcelona", "Barça"),
    "Real Madrid": (),
    "Como 1907": ("Como",),
    "Paris Saint-Germain": ("PSG", "Paris Saint Germain"),
    "Seattle Seahawks": ("Seahawks",),
    "Los Angeles Lakers": ("LA Lakers", "Lakers"),
    "San Antonio Spurs": ("San Antonio",),
    "Washington Wizards": ("Wizards", "Washington"),
    "Orlando Magic": ("Orlando",),
}
SPORTS_ONLY_ALIASES = {
    "Liverpool", "Liverpooli", "Washington", "Orlando", "San Antonio", "Arsenal",
    "Chelsea", "Como", "Barcelona", "Bayern",
}
SPORT_CATEGORIES = {
    "arsenal", "man-city", "man-united", "bayern", "como", "premier",
    "champions-league", "f1", "nba", "nfl", "seahawks", "cycling", "tennis",
    "darts", "winter-sports",
}
FOOTBALL_CATEGORIES = {"arsenal", "man-city", "man-united", "bayern", "como", "premier",
                       "champions-league"}
NBA_CITY_ALIASES = {"Washington", "Orlando", "San Antonio"}
FOOTBALL_PHOTO_TERMS = {
    "Liverpool FC": ("Liverpool v", "Liverpool vs", "Liverpool players", "Liverpool team"),
    "Everton FC": ("Everton v", "Everton vs", "Everton players", "Everton team"),
    "Arsenal FC": ("Arsenal v", "Arsenal vs", "Arsenal players", "Arsenal team"),
}
TOPICS = (
    (r"kézilabd|kézi bl", "handball match", ("handball",)),
    (r"fűtés|radiátor|energiaszegénység", "household heating radiator", ("radiator",)),
    (r"\b(?:f1|formula[- ]?1|forma[- ]?1)\b", "formula 1 race car", ("formula 1",)),
    (r"\bnapelem|napenergia", "solar photovoltaic panels", ("solar panel", "photovoltaic")),
    (r"szélerőmű|szélenergia", "wind turbines", ("wind turbine",)),
    (r"élelmiszerár|bevásárl", "supermarket groceries", ("supermarket", "grocery")),
    (r"\btőzsde|részvénypiac|\bbux\b|\bnasdaq\b", "stock exchange trading floor",
     ("stock exchange", "trading floor")),
)


def normalized_words(value):
    normalized = unicodedata.normalize("NFKD", value.casefold())
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    return re.findall(r"[^\W_]+", normalized)


def plain_text(value):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", value or "")).split())


def headline_names(value):
    # Full names can have accents, an apostrophe, a hyphen or a connecting particle.
    words = list(NAME.finditer(value))
    start = 0
    while start < len(words):
        word = words[start].group()
        if not (word.istitle() or (word.isupper() and len(word) >= 2)):
            start += 1
            continue
        end = start + 1
        while end < len(words) and end - start < 4:
            previous, current = words[end - 1], words[end]
            if value[previous.end():current.start()] != " ":
                break
            word = current.group()
            if not (word[0].isupper() or word in {"de", "van", "von", "der", "da"}):
                break
            end += 1
        while end > start + 1 and not words[end - 1].group()[0].isupper():
            end -= 1
        if end - start >= 2:
            yield value[words[start].start():words[end - 1].end()]
        start = end


def alias_matches(normalized, alias):
    phrase = " ".join(normalized_words(alias))
    return re.search(rf"\b{re.escape(phrase)}(?:tol|hoz|ben|ban|nak|nek|val|vel|ert|i|t)?\b",
                     normalized)


def photo_queries(story):
    original = (story.get("variants") or {}).get("original") or {}
    title = plain_text(story.get("title"))
    body = plain_text(original.get("body"))[:420]
    categories = set(story.get("categories") or ())
    context = (title + " " + body).casefold()
    football = FOOTBALL_CATEGORIES.intersection(categories) or re.search(
        r"derbi|labdarúg|futball|premier league", context
    )
    basketball = "nba" in categories or re.search(r"\bnba\b|kosárlabda", context)
    sport = SPORT_CATEGORIES.intersection(categories) or football or basketball
    entities = {}
    for value in (title, plain_text(original.get("title")), body):
        normalized = " ".join(normalized_words(value))
        found = {}
        for name, aliases in ENTITY_ALIASES.items():
            for alias in (name, *aliases):
                if alias in SPORTS_ONLY_ALIASES and not (
                    basketball if alias in NBA_CITY_ALIASES else football
                ):
                    continue
                if alias_matches(normalized, alias):
                    found[name] = (name, *[item for item in aliases if item not in SPORTS_ONLY_ALIASES])
                    break
        for name in headline_names(value):
            normalized_name = " ".join(normalized_words(name))
            if name in NAME_IGNORE or any(
                alias_matches(normalized_name, alias)
                for canonical in found if canonical in ENTITY_ALIASES
                for alias in (canonical, *ENTITY_ALIASES[canonical])
            ):
                continue
            found[name] = (name,)
        for name, aliases in found.items():
            entities.setdefault(name, aliases)
        if len(entities) >= 3:
            break
    if entities:
        queries = [(f'"{name}"', (*aliases, *FOOTBALL_PHOTO_TERMS.get(name, ())))
                   for name, aliases in list(entities.items())[:3]]
        preferred_name, preferred_aliases = next(iter(entities.items()))
        alternate = next((alias for alias in preferred_aliases[1:] if " " in alias), None)
        if club := next((name for name in entities if name in FOOTBALL_PHOTO_TERMS), None):
            short_name = club.removesuffix(" FC")
            queries.append((f'"{short_name}" football match',
                            (*entities[club], *FOOTBALL_PHOTO_TERMS[club])))
        elif alternate:
            queries.append((f'"{alternate}"', preferred_aliases))
        else:
            context = "sport" if sport else "portrait"
            queries.append((f'"{preferred_name}" {context}', preferred_aliases))
        return queries
    return [(query, terms) for pattern, query, terms in TOPICS
            if re.search(pattern, title.casefold())][:2]


def photo_matches(photo, names):
    filename = normalized_words(photo["title"])
    if {"logo", "flag", "icon", "map", "chart", "banner"}.intersection(filename):
        return False
    for name in names:
        words = normalized_words(name)
        orders = (words, words[::-1]) if len(words) == 2 else (words,)
        if any(filename[index:index + len(order)] == order
               for order in orders for index in range(len(filename))):
            return True
    return False


def on_host(url, hosts):
    parts = urlsplit(url or "")
    return parts.scheme == "https" and parts.netloc in hosts


def search_photos(query):
    params = urlencode({
        "action": "query", "format": "json", "formatversion": 2,
        "generator": "search", "gsrnamespace": 6, "gsrlimit": 16,
        "gsrsearch": query + " filetype:bitmap",
        "prop": "imageinfo", "iiprop": "url|mime|extmetadata", "iiurlwidth": 800,
        "iiextmetadatafilter": "Artist|Credit|Attribution|LicenseShortName|LicenseUrl",
    })
    request = Request("https://commons.wikimedia.org/w/api.php?" + params,
                      headers={"User-Agent": "NANONews/1.10 (https://github.com/ngynrbrt-prog/nanonews)"})
    with urlopen(request, timeout=4) as response:
        payload = json.load(response)
    if "error" in payload:
        raise ValueError("Commons API error")
    pages = payload.get("query", {}).get("pages", [])
    photos = []
    for page in sorted(pages, key=lambda item: item.get("index") or 0):
        info = next(iter(page.get("imageinfo", [])), {})
        if info.get("mime") not in {"image/jpeg", "image/png", "image/webp"}:
            continue
        metadata = info.get("extmetadata", {})
        def field(name):
            return metadata.get(name, {}).get("value", "")
        author = " ".join(unescape(re.sub(r"<[^>]*>", " ",
                          field("Attribution") or field("Artist"))).split())
        license_name = field("LicenseShortName")
        license_url = field("LicenseUrl")
        image = info.get("thumburl") or info.get("url")
        source = info.get("descriptionurl")
        if not author or license_name not in {"CC BY 4.0", "CC BY-SA 4.0", "CC0"}:
            continue
        if not on_host(license_url, {"creativecommons.org"}):
            continue
        if not on_host(image, {"upload.wikimedia.org", "thumb.wikimedia.org"}) or not on_host(source, {"commons.wikimedia.org"}):
            continue
        credit = " ".join(unescape(re.sub(r"<[^>]*>", " ", field("Credit"))).split())
        photos.append({"image": image, "page": source, "author": author, "credit": credit,
                "title": page.get("title", "").removeprefix("File:"),
                "license": license_name, "licenseUrl": license_url})
    return photos


def enrich_photos(stories, within_budget):
    """Return the article URLs whose Commons metadata was populated."""
    used_pages = {
        photo["page"] for story in stories
        if (photo := story.get("commonsPhoto") or {}).get("image") and photo.get("page")
    }
    results = {}
    updated = {}
    for story in stories:
        if not within_budget():
            break
        if story.get("archiveDate") or not story.get("url"):
            continue
        queries = photo_queries(story)
        query_key = sha256(repr(queries).encode("utf-8")).hexdigest()[:16]
        existing = story.get("commonsPhoto") or {}
        if existing.get("version") == PHOTO_VERSION and existing.get("queryKey") == query_key:
            continue

        candidates = {}
        complete = True
        for query, names in queries:
            if query not in results:
                if len(results) >= MAX_SEARCHES_PER_BATCH or not within_budget():
                    complete = False
                    break
                try:
                    results[query] = search_photos(query)
                except HTTPError as error:
                    print(f"Wikimedia Commons: HTTP {error.code}", flush=True)
                    return updated
                except (URLError, TimeoutError, ValueError) as error:
                    print(f"Wikimedia Commons: {type(error).__name__}", flush=True)
                    return updated
            for photo in results[query]:
                if photo_matches(photo, names):
                    candidates.setdefault(photo["page"], photo)
        if not complete:
            continue

        candidate = next((photo for page, photo in candidates.items() if page not in used_pages),
                         next(iter(candidates.values()), None))
        if candidate:
            used_pages.add(candidate["page"])
        photo = dict(candidate or {"unavailable": True}, version=PHOTO_VERSION, queryKey=query_key)
        story["commonsPhoto"] = photo
        updated[story["url"]] = photo
    return updated
