import os
import sys
import json
import time
import threading
import argparse
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import urllib.request
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import pandas as pd

def get_eastern_now():
    """Returns current datetime in US Eastern Time (handling EDT/EST automatically)."""
    try:
        return datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        now_utc = datetime.now(timezone.utc)
        month = now_utc.month
        offset_hours = -4 if 3 <= month <= 11 else -5
        return now_utc.astimezone(timezone(timedelta(hours=offset_hours)))

def format_to_eastern(iso_str):
    """Converts an ISO 8601 UTC timestamp string to US Eastern Time in 12-hour format (YYYY-MM-DD hh:mm:ss AM/PM)."""
    if not iso_str:
        return ""
    try:
        clean_iso = iso_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean_iso)
        try:
            dt_eastern = dt.astimezone(ZoneInfo("America/New_York"))
        except Exception:
            month = dt.month
            offset_hours = -4 if 3 <= month <= 11 else -5
            dt_eastern = dt.astimezone(timezone(timedelta(hours=offset_hours)))
        return dt_eastern.strftime("%Y-%m-%d %I:%M:%S %p")
    except Exception:
        return iso_str.replace("T", " ").replace("Z", "")

# Google Sheets Config
CREDENTIALS_FILE = "credentials.json"
SPREADSHEET_ID = "1V03afDSY0tWIbqQAJhOcuv2A13Z9eJoi0XKs9zoc7Nk"

# APIs
NOVIG_GQL_URL = "https://api.novig.us/v1/graphql"
ODDS_API_BASE = "https://api.the-odds-api.com/v4"

# Player Prop Markets supported per sport
PROP_MARKETS = {
    "americanfootball_nfl": [
        "player_pass_tds", "player_pass_yds", "player_pass_completions",
        "player_rush_yds", "player_rush_attempts",
        "player_reception_yds", "player_receptions", "player_anytime_td"
    ],
    "americanfootball_ncaaf": [
        "player_pass_tds", "player_pass_yds", "player_rush_yds",
        "player_reception_yds", "player_anytime_td"
    ],
    "baseball_mlb": [
        "pitcher_strikeouts", "batter_hits", "batter_total_bases",
        "batter_home_runs", "batter_rbis"
    ],
    "basketball_nba": [
        "player_points", "player_rebounds", "player_assists",
        "player_threes", "player_points_rebounds_assists"
    ],
    "basketball_wnba": [
        "player_points", "player_rebounds", "player_assists", "player_threes"
    ],
    "icehockey_nhl": [
        "player_points", "player_goals", "player_assists", "player_shots_on_goal"
    ]
}

MARKET_LABELS = {
    "player_pass_tds": "Passing Touchdowns",
    "player_pass_yds": "Passing Yards",
    "player_pass_completions": "Pass Completions",
    "player_rush_yds": "Rushing Yards",
    "player_rush_attempts": "Rushing Attempts",
    "player_reception_yds": "Receiving Yards",
    "player_receptions": "Receptions",
    "player_anytime_td": "Anytime Touchdown",
    "pitcher_strikeouts": "Strikeouts",
    "batter_hits": "Hits",
    "batter_total_bases": "Total Bases",
    "batter_home_runs": "Home Runs",
    "batter_rbis": "RBIs",
    "player_points": "Points",
    "player_rebounds": "Rebounds",
    "player_assists": "Assists",
    "player_threes": "Three Pointers",
    "player_points_rebounds_assists": "Pts + Reb + Ast",
    "player_goals": "Goals",
    "player_shots_on_goal": "Shots on Goal"
}

PROPS_SPORT_CONFIG = [
    ("Props - NFL (americanfootball_nfl)", "americanfootball_nfl", "TRUE"),
    ("Props - NCAAF (americanfootball_ncaaf)", "americanfootball_ncaaf", "FALSE"),
    ("Props - MLB (baseball_mlb)", "baseball_mlb", "TRUE"),
    ("Props - NBA (basketball_nba)", "basketball_nba", "FALSE"),
    ("Props - WNBA (basketball_wnba)", "basketball_wnba", "FALSE"),
    ("Props - NHL (icehockey_nhl)", "icehockey_nhl", "FALSE"),
]

def get_google_sheet():
    """Connects to Google Sheets using service account credentials from file or GOOGLE_CREDENTIALS env var."""
    scope = ["https://spreadsheets.google.com/feeds", "https://www.googleapis.com/auth/drive"]
    creds = None

    script_creds_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), CREDENTIALS_FILE)
    if os.path.exists(CREDENTIALS_FILE):
        creds = ServiceAccountCredentials.from_json_keyfile_name(CREDENTIALS_FILE, scope)
    elif os.path.exists(script_creds_path):
        creds = ServiceAccountCredentials.from_json_keyfile_name(script_creds_path, scope)
    elif os.environ.get("GOOGLE_CREDENTIALS"):
        try:
            creds_dict = json.loads(os.environ["GOOGLE_CREDENTIALS"])
            creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
        except Exception as e:
            print(f"Error parsing GOOGLE_CREDENTIALS environment variable: {e}")
            sys.exit(1)
    else:
        print(f"Error: '{CREDENTIALS_FILE}' not found and GOOGLE_CREDENTIALS env var not set.")
        print("Please follow setup instructions or set GOOGLE_CREDENTIALS in your GitHub repository secrets.")
        sys.exit(1)

    client = gspread.authorize(creds)
    
    try:
        sheet = client.open_by_key(SPREADSHEET_ID)
        return sheet
    except gspread.exceptions.SpreadsheetNotFound:
        print(f"Error: Google Sheet with ID '{SPREADSHEET_ID}' not found.")
        print("Make sure you have shared the sheet with the Service Account email address.")
        sys.exit(1)

def ensure_settings_rows(settings_sheet):
    """Ensures player props settings exist in Settings tab."""
    try:
        records = settings_sheet.col_values(1)
        keys = [r.strip() for r in records]
        
        status_idx = None
        for i, k in enumerate(keys, start=1):
            if "STATUS" in k:
                status_idx = i
                break

        if "Golf (all active tournaments & matches)" not in keys:
            golf_idx = None
            if "Tennis (all active tournaments)" in keys:
                golf_idx = keys.index("Tennis (all active tournaments)") + 2
            elif "--- PLAYER PROPS (SPORT SELECTOR) ---" in keys:
                golf_idx = keys.index("--- PLAYER PROPS (SPORT SELECTOR) ---") + 1
            elif status_idx:
                golf_idx = status_idx
            if golf_idx:
                settings_sheet.insert_row(["Golf (all active tournaments & matches)", "TRUE"], index=golf_idx)
                if status_idx and golf_idx <= status_idx:
                    status_idx += 1
            else:
                settings_sheet.append_row(["Golf (all active tournaments & matches)", "TRUE"])
            records = settings_sheet.col_values(1)
            keys = [r.strip() for r in records]
            for i, k in enumerate(keys, start=1):
                if "STATUS" in k:
                    status_idx = i
                    break
                
        if "--- PLAYER PROPS (SPORT SELECTOR) ---" not in keys:
            target_idx = status_idx
            if "Fetch Player Props" in keys:
                target_idx = keys.index("Fetch Player Props") + 1
            if target_idx:
                settings_sheet.insert_row(["--- PLAYER PROPS (SPORT SELECTOR) ---", ""], index=target_idx)
                if status_idx and target_idx <= status_idx:
                    status_idx += 1
            else:
                settings_sheet.append_row(["--- PLAYER PROPS (SPORT SELECTOR) ---", ""])
                
        records = settings_sheet.col_values(1)
        keys = [r.strip() for r in records]
        for i, k in enumerate(keys, start=1):
            if "STATUS" in k:
                status_idx = i
                break

        if "Golf (all active tournaments & matches)" not in keys:
            golf_idx = None
            if "Tennis (all active tournaments)" in keys:
                golf_idx = keys.index("Tennis (all active tournaments)") + 2
            elif "--- PLAYER PROPS (SPORT SELECTOR) ---" in keys:
                golf_idx = keys.index("--- PLAYER PROPS (SPORT SELECTOR) ---") + 1
            elif status_idx:
                golf_idx = status_idx
            if golf_idx:
                settings_sheet.insert_row(["Golf (all active tournaments & matches)", "TRUE"], index=golf_idx)
                if status_idx and golf_idx <= status_idx:
                    status_idx += 1
            else:
                settings_sheet.append_row(["Golf (all active tournaments & matches)", "TRUE"])
            records = settings_sheet.col_values(1)
            keys = [r.strip() for r in records]
            for i, k in enumerate(keys, start=1):
                if "STATUS" in k:
                    status_idx = i
                    break

        if "Fetch Player Props" not in keys:
            if status_idx:
                settings_sheet.insert_row(["Fetch Player Props", "TRUE"], index=status_idx)
                status_idx += 1
            else:
                settings_sheet.append_row(["Fetch Player Props", "TRUE"])
                
        if "Props Time Horizon (Hours)" not in keys:
            if status_idx:
                settings_sheet.insert_row(["Props Time Horizon (Hours)", "36"], index=status_idx)
                status_idx += 1
            else:
                settings_sheet.append_row(["Props Time Horizon (Hours)", "36"])
                
        for label, _, default_val in PROPS_SPORT_CONFIG:
            if label not in keys:
                if status_idx:
                    settings_sheet.insert_row([label, default_val], index=status_idx)
                    status_idx += 1
                else:
                    settings_sheet.append_row([label, default_val])
    except Exception as e:
        print("Warning: Could not check/insert settings rows:", e)

def read_settings(settings_sheet):
    """Reads settings key-values dynamically from the Settings tab."""
    records = settings_sheet.get_all_values()
    settings = {}
    for row in records:
        if len(row) >= 2 and row[0].strip():
            key = row[0].strip()
            val = row[1].strip()
            # Convert true/false strings to booleans
            if val.lower() == "true":
                settings[key] = True
            elif val.lower() == "false":
                settings[key] = False
            else:
                settings[key] = val
    return settings

def update_status(settings_sheet, message):
    """Updates the status timestamp and message in the Settings tab."""
    timestamp = get_eastern_now().strftime("%Y-%m-%d %I:%M:%S %p ET")
    labels = settings_sheet.col_values(1)
    
    last_updated_row = None
    status_msg_row = None
    
    for idx, label in enumerate(labels, start=1):
        if label.strip() == "Last Updated":
            last_updated_row = idx
        elif label.strip() == "Status Message":
            status_msg_row = idx
            
    if last_updated_row:
        settings_sheet.update_cell(last_updated_row, 2, timestamp)
    if status_msg_row:
        settings_sheet.update_cell(status_msg_row, 2, message)

def map_sport_to_novig_league(sport_key):
    """Maps standard sport keys to Novig's internal league codes."""
    sk = sport_key.lower()
    if "nfl" in sk: return ["NFL"]
    if "ncaaf" in sk: return ["NCAAF"]
    if "nba" in sk: return ["NBA"]
    if "ncaab" in sk: return ["NCAAB"]
    if "wnba" in sk: return ["WNBA"]
    if "wncaab" in sk: return ["NCAAW"]
    if "mlb" in sk: return ["MLB"]
    if "nhl" in sk: return ["NHL"]
    if "tennis" in sk: return ["ATP", "WTA"]
    if "golf" in sk or "pga" in sk: return ["PGA", "GOLF", "LIV"]
    return []

def get_active_tennis_sports(api_key):
    """Queries active tennis tournament keys from The Odds API (free call)."""
    url = f"{ODDS_API_BASE}/sports/?apiKey={api_key}"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req) as res:
            sports = json.loads(res.read().decode("utf-8"))
            return [s["key"] for s in sports if s["key"].startswith("tennis_")]
    except Exception as e:
        print("Warning: Failed to fetch active tennis sports:", e)
        return []

def get_active_golf_sports(api_key):
    """Queries active golf tournament and match keys from The Odds API (free call)."""
    url = f"{ODDS_API_BASE}/sports/?apiKey={api_key}"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req) as res:
            sports = json.loads(res.read().decode("utf-8"))
            return [s["key"] for s in sports if s["key"].startswith("golf_")]
    except Exception as e:
        print("Warning: Failed to fetch active golf sports:", e)
        return []

def fetch_odds_api(api_key, sports, bookmakers, odds_format):
    """Fetches lines from The Odds API for all active books and sports.
    Returns (odds_rows, events_by_sport, links_map).
    """
    odds_rows = []
    events_by_sport = {}
    links_map = {}
    
    regions = "us"
    if "novig" in bookmakers:
        regions = "us,us_ex"
        
    for sport in sports:
        print(f"Fetching {sport} from The Odds API...")
        is_golf = sport.startswith("golf_")
        markets_param = "outrights" if is_golf else "h2h,spreads,totals"
        url = (
            f"{ODDS_API_BASE}/sports/{sport}/odds/"
            f"?apiKey={api_key}&regions={regions}&markets={markets_param}"
            f"&oddsFormat={odds_format}&bookmakers={','.join(bookmakers)}&includeLinks=true"
        )
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req) as res:
                events = json.loads(res.read().decode("utf-8"))
                events_by_sport[sport] = events
                for event in events:
                    event_id = event["id"]
                    sport_title = event.get("sport_title") or sport
                    commence_time = event.get("commence_time", "")
                    home_team = event.get("home_team") or sport_title
                    away_team = event.get("away_team") or ("Tournament Field" if is_golf else "")
                    
                    for book in event.get("bookmakers", []):
                        book_title = book["title"]
                        last_update = book["last_update"]
                        book_link = book.get("link") or ""
                        if book_link and (event_id, book_title) not in links_map:
                            links_map[(event_id, book_title)] = book_link
                        
                        for market in book.get("markets", []):
                            market_key = market["key"]
                            market_link = market.get("link") or ""
                            for outcome in market.get("outcomes", []):
                                name = outcome["name"]
                                price = outcome["price"]
                                point = outcome.get("point", "")
                                best_link = outcome.get("link") or market_link or book_link
                                if best_link:
                                    links_map[(event_id, book_title, market_key, name, str(point))] = best_link
                                formatted_commence = format_to_eastern(commence_time)
                                formatted_update = format_to_eastern(last_update)
                                odds_rows.append([
                                    event_id, sport_title, formatted_commence,
                                    home_team, away_team, book_title,
                                    market_key, name, point, price, formatted_update
                                ])
        except Exception as e:
            print(f"Error fetching {sport} from The Odds API: {e}")
            
    return odds_rows, events_by_sport, links_map

def fetch_player_props(api_key, events_by_sport, bookmakers, odds_format, horizon_hours=36, allowed_sports=None):
    """Fetches player props from The Odds API for games scheduled within horizon_hours for allowed sports."""
    props_rows = []
    prop_links_map = {}
    now_utc = datetime.now(timezone.utc)
    cutoff_utc = now_utc + timedelta(hours=horizon_hours)
    
    regions = "us"
    if "novig" in bookmakers:
        regions = "us,us_ex"
        
    for sport, events in events_by_sport.items():
        if sport not in PROP_MARKETS:
            continue
            
        if allowed_sports is not None and sport not in allowed_sports:
            continue
            
        markets = PROP_MARKETS[sport]
        markets_str = ",".join(markets)
        
        for event in events:
            # Filter games by commence time
            try:
                ev_time_str = event["commence_time"].replace("Z", "+00:00")
                ev_dt = datetime.fromisoformat(ev_time_str)
                # Include games from 4 hours ago (in-game/recent) up to horizon_hours into future
                if not (now_utc - timedelta(hours=4) <= ev_dt <= cutoff_utc):
                    continue
            except Exception:
                pass
                
            eid = event["id"]
            away = event["away_team"]
            home = event["home_team"]
            matchup = f"{away} @ {home}"
            sport_title = event.get("sport_title", sport)
            commence_time = event["commence_time"]
            
            print(f"Fetching props for {matchup} ({sport_title})...")
            url = (
                f"{ODDS_API_BASE}/sports/{sport}/events/{eid}/odds"
                f"?apiKey={api_key}&regions={regions}&markets={markets_str}"
                f"&oddsFormat={odds_format}&bookmakers={','.join(bookmakers)}&includeLinks=true"
            )
            try:
                req = urllib.request.Request(url, method="GET")
                with urllib.request.urlopen(req) as res:
                    data = json.loads(res.read().decode("utf-8"))
                    for book in data.get("bookmakers", []):
                        b_title = book.get("title", "")
                        b_link = book.get("link") or ""
                        if b_link and (eid, b_title) not in prop_links_map:
                            prop_links_map[(eid, b_title)] = b_link
                        for market in book.get("markets", []):
                            m_key = market.get("key", "")
                            m_label = MARKET_LABELS.get(m_key, m_key)
                            m_link = market.get("link") or ""
                            last_update = market.get("last_update", "")
                            for outcome in market.get("outcomes", []):
                                p_name = outcome.get("description", "")
                                o_name = outcome.get("name", "")
                                line = outcome.get("point", "")
                                price = outcome.get("price", "")
                                if not p_name and o_name:
                                    p_name = o_name
                                    o_name = "Yes"
                                best_link = outcome.get("link") or m_link or b_link
                                if best_link:
                                    prop_links_map[(eid, b_title, m_label, p_name, o_name, str(line))] = best_link
                                    
                                formatted_commence = format_to_eastern(commence_time)
                                formatted_update = format_to_eastern(last_update)
                                props_rows.append([
                                    eid, sport_title, formatted_commence, matchup,
                                    p_name, m_label, o_name, line, b_title, price, formatted_update
                                ])
            except Exception as e:
                print(f"Error fetching props for {matchup}: {e}")
                
            time.sleep(0.1)
            
    return props_rows, prop_links_map

def prob_to_american(prob, format_type="american"):
    """Converts a decimal probability to American or standard decimal odds."""
    if not prob or prob <= 0 or prob >= 1:
        return ""
    if format_type == "decimal":
        return round(1 / prob, 2)
    # American format
    if prob > 0.5:
        return int(round(-(prob / (1 - prob)) * 100))
    else:
        return int(round(((1 - prob) / prob) * 100))

import os
import time
import json
import base64
import hashlib
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed

def get_trading_key():
    key_id = os.environ.get("NOVIG_KEY_ID")
    pem_path = os.environ.get("NOVIG_PEM_PATH", "trading_key.pem")
    pem_data = os.environ.get("NOVIG_PRIVATE_KEY")
    
    # Check if user has it configured (local fallback uses C:/Users/Brian/trading_key.pem)
    if not key_id:
        # Fallback to hardcoded local for ease of testing based on the screenshot
        key_id = "8cf32c2e-97e3-40ad-9b04-775c033eb9fb"
        pem_path = "C:/Users/Brian/trading_key.pem"
        
    try:
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        if pem_data:
            pem_data = pem_data.replace('\\n', '\n')
            if '-----BEGIN PRIVATE KEY-----' in pem_data:
                # Github Secrets can completely mangle PEM newlines
                import re
                pem_data = re.sub(r'(-----BEGIN PRIVATE KEY-----)\s*(.*?)\s*(-----END PRIVATE KEY-----)',
                                  lambda m: m.group(1) + '\n' + '\n'.join([m.group(2).replace(' ', '').replace('\n', '')[i:i+64] for i in range(0, len(m.group(2).replace(' ', '').replace('\n', '')), 64)]) + '\n' + m.group(3),
                                  pem_data, flags=re.DOTALL)
            private_key = load_pem_private_key(pem_data.encode(), None)
        else:
            with open(pem_path, "rb") as f:
                private_key = load_pem_private_key(f.read(), None)
        return key_id, private_key
    except Exception as e:
        print(f"Error loading Novig Trading Key: {e}")
        return None

def call_novig_api(key, method, path, query="", body=None):
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import hashes
    HOST = "https://api.novig.com"
    if key is None:
        url = HOST + path.replace('/v3/catalog/', '/v3/public/catalog/') + (f"?{query}" if query else "")
        return requests.request(method, url)
        
    key_id, private = key
    data = b"" if body is None else json.dumps(body).encode()
    ts = str(int(time.time() * 1000))
    digest = hashlib.sha256(data).hexdigest()
    text = "\n".join(["NOVIG-V3", ts, method, path, query, digest])
    
    try:
        signature = base64.b64encode(private.sign(text.encode(), ec.ECDSA(hashes.SHA256())))
    except TypeError:
        signature = base64.b64encode(private.sign(text.encode()))
        
    url = HOST + path + (f"?{query}" if query else "")
    headers = {
        "Novig-Key-Id": key_id,
        "Novig-Timestamp": ts,
        "Novig-Signature": signature.decode(),
        "Content-Type": "application/json",
    }
    
    return requests.request(method, url, data=data, headers=headers)


def classify_outcome(event_name, market_type, o_desc, competitor_name):
    o_lower = o_desc.lower()
    if market_type == "TOTAL":
        if "over" in o_lower: return "Over"
        elif "under" in o_lower: return "Under"
        return ""
        
    event_lower = event_name.lower()
    split_chars = [" @ ", " at ", " vs ", " v "]
    away_team = ""
    home_team = ""
    for char in split_chars:
        if char in event_lower:
            parts = event_lower.split(char)
            away_team = parts[0].strip()
            home_team = parts[1].strip()
            break
            
    if not away_team or not home_team:
        return ""
        
    comp_lower = competitor_name.lower() if competitor_name else o_lower
    cleaned_comp = comp_lower.split("-")[0].split("+")[0].strip()
    
    if cleaned_comp in away_team or away_team in cleaned_comp: return "Away"
    elif cleaned_comp in home_team or home_team in cleaned_comp: return "Home"
        
    away_acronym = "".join([t[0] for t in away_team.split() if t not in ["and", "or"]])
    home_acronym = "".join([t[0] for t in home_team.split() if t not in ["and", "or"]])
    if away_acronym == cleaned_comp: return "Away"
    elif home_acronym == cleaned_comp: return "Home"
        
    return ""

def fetch_novig_depth(leagues, odds_format, odds_data=[]):
    key = get_trading_key()
    if key:
        # Test if the key actually works
        test_res = call_novig_api(key, "GET", "/v3/catalog/events", "limit=1")
        if test_res.status_code == 401 or test_res.status_code == 403:
            print(f"Novig Trading Key is invalid or unauthorized ({test_res.status_code}). Falling back to public API.")
            key = None

    if not key:
        print("No Novig Trading Key configured or key is invalid. Falling back to rate-limited public API.")
        
    depth_rows = []
    try:
        print("Querying Novig V3 API for events and markets...")
        
        # Identify matches we actually care about
        target_matchups = set()
        for row in odds_data:
            if row[3] and row[4] and row[6] != "outrights":
                target_matchups.add((row[3].lower(), row[4].lower())) # home, away
                
        events_map = {}
        events_league_map = {}
        target_event_ids = []
        for league in leagues:
            cursor = ""
            while True:
                q = f"after={cursor}&league={league}&limit=5000" if cursor else f"league={league}&limit=5000"
                res = call_novig_api(key, "GET", "/v3/catalog/events", q)
                if res.status_code == 200:
                    data = res.json()
                    for ev in data.get("items", []):
                        ev_desc = ev["description"]
                        events_map[ev["eventId"]] = ev_desc
                        events_league_map[ev["eventId"]] = league
                        
                        ev_lower = ev_desc.lower()
                        # Simple inclusion matching for target teams (always include active Golf events)
                        matched = False
                        if league in ["PGA", "GOLF", "LIV"] or not target_matchups:
                            matched = True
                        else:
                            for h_team, a_team in target_matchups:
                                h_words = set(w for w in h_team.split() if len(w) > 3 and w not in ["state", "university"])
                                a_words = set(w for w in a_team.split() if len(w) > 3 and w not in ["state", "university"])
                                ev_words = set(ev_lower.split())
                                has_home = (h_team in ev_lower) or bool(h_words.intersection(ev_words))
                                has_away = (a_team in ev_lower) or bool(a_words.intersection(ev_words))
                                if has_home and has_away:
                                    matched = True
                                    break
                                    
                        if matched:
                            target_event_ids.append(ev["eventId"])
                            
                    cursor = data.get("next")
                    if not cursor: break
                else:
                    break
                    
        # 2. Fetch ALL Markets globally and filter in memory (public API ignores event filter)
        markets = []
        target_set = set(target_event_ids)
        cursor = ""
        while True:
            q = f"after={cursor}&limit=5000" if cursor else f"limit=5000"
            res = call_novig_api(key, "GET", "/v3/catalog/markets", q)
            if res.status_code == 200:
                data = res.json()
                for m in data.get("items", []):
                    ev_id = m.get('eventId')
                    if ev_id not in target_set:
                        continue
                    is_golf_ev = events_league_map.get(ev_id) in ["PGA", "GOLF", "LIV"]
                    if is_golf_ev or m['marketType'] in ['SPREAD', 'TOTAL', 'MONEY', 'MONEYLINE']:
                        m_desc = m.get('name', '').lower() + ' ' + m.get('description', '').lower()
                        if not is_golf_ev and ('half' in m_desc or 'quarter' in m_desc or 'period' in m_desc or 'inning' in m_desc or '1q' in m_desc or '2q' in m_desc or '3q' in m_desc or '4q' in m_desc or '1h' in m_desc or '2h' in m_desc):
                            continue
                        if len(m.get('outcomes', [])) == 2:
                            markets.append(m)
                cursor = data.get("next")
                if not cursor: break
            else:
                break
                    
        # Filter markets to only those whose strike matches The Odds API
        if odds_data:
            valid_strikes_by_event = {}
            for row in odds_data:
                if len(row) >= 9:
                    a_team, h_team, m_key, pt = row[4], row[3], row[6], row[8]
                    if pt != "" and a_team and h_team:
                        ev_name = f"{a_team.title()} @ {h_team.title()}"
                        if ev_name not in valid_strikes_by_event:
                            valid_strikes_by_event[ev_name] = {"SPREAD": set(), "TOTAL": set()}
                        if m_key == "spreads": valid_strikes_by_event[ev_name]["SPREAD"].add(abs(float(pt)))
                        elif m_key == "totals": valid_strikes_by_event[ev_name]["TOTAL"].add(float(pt))
            
            filtered_markets = []
            for m in markets:
                ev_id = m.get('eventId')
                ev_name = events_map.get(ev_id)
                m_type = m['marketType']
                if events_league_map.get(ev_id) in ["PGA", "GOLF", "LIV"] or m_type in ['MONEY', 'MONEYLINE']:
                    filtered_markets.append(m)
                elif m_type in ['SPREAD', 'TOTAL'] and ev_name in valid_strikes_by_event:
                    strike_str = m.get('strike', '')
                    if strike_str:
                        val = abs(float(strike_str)) if m_type == 'SPREAD' else float(strike_str)
                        if val in valid_strikes_by_event[ev_name][m_type]:
                            filtered_markets.append(m)
            markets = filtered_markets

        print(f"Discovered {len(markets)} targeted two-outcome markets across {leagues}.")
        
        def fetch_book(m):
            mid = m["marketId"]
            delay = 1
            for _ in range(5):
                book_res = call_novig_api(key, "GET", f"/v3/catalog/markets/{mid}/book", "depth=3")
                if book_res.status_code == 200:
                    m["book"] = book_res.json()
                    break
                elif book_res.status_code == 429:
                    time.sleep(delay)
                    delay *= 2
                else:
                    break
            return m
            
        print(f"Fetching {len(markets)} real-time orderbooks concurrently...")
        start = time.time()
        market_results = []
        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = {executor.submit(fetch_book, m): m for m in markets}
            for future in as_completed(futures):
                try:
                    res = future.result()
                    if "book" in res: market_results.append(res)
                except Exception: pass
        print(f"Fetched {len(market_results)} orderbooks in {time.time() - start:.2f}s")
        
        for m in market_results:
            ev_id = m["eventId"]
            ev_name = events_map.get(ev_id, "")
            league = events_league_map.get(ev_id, leagues[0] if leagues else "")
                
            out_A = m["outcomes"][0]
            out_B = m["outcomes"][1]
            book = m.get("book", {})
            orders_dict = book.get("orders", {})
            
            oid_A = out_A["outcomeId"]
            oid_B = out_B["outcomeId"]
            book_keys = list(orders_dict.keys())
            if oid_A not in orders_dict and len(book_keys) == 2:
                if oid_B in book_keys: oid_A = [k for k in book_keys if k != oid_B][0]
            if oid_B not in orders_dict and len(book_keys) == 2:
                if oid_A in book_keys: oid_B = [k for k in book_keys if k != oid_A][0]
                
            bids_A = [{"price": float(o["price"]), "qty": float(o["qty"]) / 100.0, "isBid": True} for o in orders_dict.get(oid_A, []) if (float(o["qty"]) / 100.0) >= 1.0]
            bids_B = [{"price": float(o["price"]), "qty": float(o["qty"]) / 100.0, "isBid": True} for o in orders_dict.get(oid_B, []) if (float(o["qty"]) / 100.0) >= 1.0]
            
            class_A = classify_outcome(ev_name, m["marketType"], out_A["name"], "")
            class_B = classify_outcome(ev_name, m["marketType"], out_B["name"], "")
            if m["marketType"] in ["MONEY", "MONEYLINE", "SPREAD", "SPREADS"]:
                if not class_A: class_A = "Home"
                if not class_B: class_B = "Away"
            strike_str = m.get("strike", "") or ""
            
            for idx, bid in enumerate(bids_B[:3]):
                back_price = 1 - bid["price"]
                odds = prob_to_american(back_price, odds_format)
                depth_rows.append([ev_name, league, m["marketType"], out_A["name"], strike_str, "Back", odds, round(bid["qty"] * back_price, 2), idx + 1, class_A])
            for idx, bid in enumerate(bids_A[:3]):
                lay_price = bid["price"]
                odds = prob_to_american(lay_price, odds_format)
                depth_rows.append([ev_name, league, m["marketType"], out_A["name"], strike_str, "Lay", odds, round(bid["qty"] * (1 - lay_price), 2), idx + 1, class_A])
                
            for idx, bid in enumerate(bids_A[:3]):
                back_price = 1 - bid["price"]
                odds = prob_to_american(back_price, odds_format)
                depth_rows.append([ev_name, league, m["marketType"], out_B["name"], strike_str, "Back", odds, round(bid["qty"] * back_price, 2), idx + 1, class_B])
            for idx, bid in enumerate(bids_B[:3]):
                lay_price = bid["price"]
                odds = prob_to_american(lay_price, odds_format)
                depth_rows.append([ev_name, league, m["marketType"], out_B["name"], strike_str, "Lay", odds, round(bid["qty"] * (1 - lay_price), 2), idx + 1, class_B])
                
    except Exception as e:
        import traceback
        traceback.print_exc()
        print("Error fetching detailed Novig depth:", e)
        
    return depth_rows


def find_novig_quote(home_team, away_team, market_key, outcome_name, point, depth_data):
    """Matches an outcome row to its corresponding Level 1 Back odds and liquidity from Novig GQL depth."""
    if not depth_data:
        return None, ""
        
    target_types = []
    if market_key == "h2h":
        target_types = ["MONEY", "MONEYLINE"]
    elif market_key == "spreads":
        target_types = ["SPREAD"]
    elif market_key == "totals":
        target_types = ["TOTAL"]
    elif market_key == "outrights":
        out_lower = outcome_name.lower()
        tourn_words = set(w for w in home_team.lower().split() if len(w) > 3 and w not in ["tournament", "winner", "golf", "championship"])
        for row in depth_data:
            ev_name, league, m_type, o_name, strike, side, odds, max_bet_risk, depth_level, o_class = row
            if side != "Back" or str(depth_level) != "1":
                continue
            if league not in ["PGA", "GOLF", "LIV"]:
                continue
            o_low = o_name.lower()
            if out_lower in o_low and " no" not in o_low:
                ev_low = ev_name.lower()
                if not tourn_words or any(w in ev_low for w in tourn_words):
                    return odds, max_bet_risk
        return None, ""
        
    home_lower = home_team.lower()
    away_lower = away_team.lower()
    out_lower = outcome_name.lower()
    
    is_home = (out_lower in home_lower or home_lower in out_lower)
    is_away = (out_lower in away_lower or away_lower in out_lower)
    
    home_words = set(w for w in home_lower.split() if len(w) > 3 and w not in ["state", "university"])
    away_words = set(w for w in away_lower.split() if len(w) > 3 and w not in ["state", "university"])
    
    for row in depth_data:
        # Row layout: [event_name, league, market_type, outcome_name, strike, side, odds, max_bet_risk, depth_level, outcome_class]
        ev_name, _, m_type, o_name, strike, side, odds, max_bet_risk, depth_level, o_class = row
        
        # We only want the best Back liquidity (Level 1)
        if side != "Back" or str(depth_level) != "1":
            continue
            
        if m_type not in target_types:
            continue
            
        # Check event name matches (BOTH home and away teams must be represented)
        ev_lower = ev_name.lower()
        ev_words = set(ev_lower.split())
        has_home = (home_lower in ev_lower) or bool(home_words.intersection(ev_words))
        has_away = (away_lower in ev_lower) or bool(away_words.intersection(ev_words))
        if not (has_home and has_away):
            continue
            
        # Match by market
        if market_key == "h2h":
            if is_home and o_class == "Home":
                return odds, max_bet_risk
            if is_away and o_class == "Away":
                return odds, max_bet_risk
            # Fallback on outcome name matching if classification wasn't Home/Away
            cleaned_o_name = o_name.lower().split("-")[0].split("+")[0].strip()
            if is_home and (cleaned_o_name in home_lower or home_lower in cleaned_o_name):
                return odds, max_bet_risk
            if is_away and (cleaned_o_name in away_lower or away_lower in cleaned_o_name):
                return odds, max_bet_risk
                
        elif market_key == "spreads":
            try:
                pt_val = float(point)
                stk_val = float(strike)
                # If Home, point should equal strike. If Away, point should equal -strike.
                if is_home and o_class == "Home" and abs(pt_val - stk_val) < 0.01:
                    return odds, max_bet_risk
                if is_away and o_class == "Away" and abs(pt_val - (-stk_val)) < 0.01:
                    return odds, max_bet_risk
            except Exception:
                pass
                
        elif market_key == "totals":
            try:
                pt_val = float(point)
                stk_val = float(strike)
                if abs(pt_val - stk_val) < 0.01:
                    if "over" in out_lower and o_class == "Over":
                        return odds, max_bet_risk
                    if "under" in out_lower and o_class == "Under":
                        return odds, max_bet_risk
            except Exception:
                pass
                
    return None, ""

def export_mobile_data(odds_data_with_liq, props_data, links_map=None, prop_links_map=None, output_path="mobile_data.json", existing_props=None):
    """Exports lightweight JSON bundle for mobile web app and returns the dict."""
    links_map = links_map or {}
    prop_links_map = prop_links_map or {}
    try:
        def american_to_implied(price):
            try:
                p = float(price)
                if p > 0:
                    return 100.0 / (p + 100.0)
                elif p < 0:
                    return abs(p) / (abs(p) + 100.0)
            except Exception:
                pass
            return 0.5

        def novig_taker_implied(price, coeff=0.03):
            p = american_to_implied(price)
            return p + coeff * p * (1.0 - p)

        def sport_to_label(s):
            s_lower = str(s).lower()
            if "wnba" in s_lower: return "WNBA"
            if "ncaaf" in s_lower: return "NCAAF"
            if "ncaab" in s_lower: return "NCAAB"
            if "nfl" in s_lower: return "NFL"
            if "mlb" in s_lower or "baseball" in s_lower: return "MLB"
            if "nhl" in s_lower or "hockey" in s_lower: return "NHL"
            if "nba" in s_lower or "basketball" in s_lower: return "NBA"
            if "tennis" in s_lower or "atp" in s_lower or "wta" in s_lower: return "TENNIS"
            if "golf" in s_lower or "pga" in s_lower or "masters" in s_lower or "open" in s_lower or "liv" in s_lower: return "GOLF"
            return s.upper()

        TWO_WORD_MASCOTS = {
            "crimson tide", "great danes", "sun devils", "red wolves", "black knights",
            "blue devils", "blue jackets", "big red", "big green", "blue demons",
            "blue hens", "red wings", "yellow jackets", "rainbow warriors", "fighting illini",
            "mountain hawks", "ragin cajuns", "ragin' cajuns", "black bears", "red foxes",
            "thundering herd", "blue raiders", "golden gophers", "wolf pack", "tar heels",
            "mean green", "fighting irish", "nittany lions", "scarlet knights", "golden eagles",
            "horned frogs", "red raiders", "green wave", "golden hurricane", "river hawks",
            "golden knights", "demon deacons", "red sox", "white sox", "blue jays",
            "trail blazers", "maple leafs", "golden grizzlies", "golden flashes", "golden lions",
            "golden bears", "red storm", "red flash", "red hawks", "blue hose",
            "fighting hawks", "fighting camels", "screaming eagles", "purple eagles", "flying dutchmen"
        }

        def get_school_name(name):
            if not name:
                return ""
            parts = name.strip().split()
            if len(parts) <= 1:
                return name.strip()
            if len(parts) >= 3 and " ".join(parts[-2:]).lower() in TWO_WORD_MASCOTS:
                return " ".join(parts[:-2])
            return " ".join(parts[:-1])

        def get_team_abbr(name):
            import re
            special = {
                # NFL
                "Arizona Cardinals": "ARI", "Atlanta Falcons": "ATL", "Baltimore Ravens": "BAL", "Buffalo Bills": "BUF",
                "Carolina Panthers": "CAR", "Chicago Bears": "CHI", "Cincinnati Bengals": "CIN", "Cleveland Browns": "CLE",
                "Dallas Cowboys": "DAL", "Denver Broncos": "DEN", "Detroit Lions": "DET", "Green Bay Packers": "GB",
                "Houston Texans": "HOU", "Indianapolis Colts": "IND", "Jacksonville Jaguars": "JAX", "Kansas City Chiefs": "KC",
                "Las Vegas Raiders": "LV", "Los Angeles Chargers": "LAC", "Los Angeles Rams": "LAR", "Miami Dolphins": "MIA",
                "Minnesota Vikings": "MIN", "New England Patriots": "NE", "New Orleans Saints": "NO", "New York Giants": "NYG",
                "New York Jets": "NYJ", "Philadelphia Eagles": "PHI", "Pittsburgh Steelers": "PIT", "San Francisco 49ers": "SF",
                "Seattle Seahawks": "SEA", "Tampa Bay Buccaneers": "TB", "Tennessee Titans": "TEN", "Washington Commanders": "WAS",
                # NBA
                "Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN", "Charlotte Hornets": "CHA",
                "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE", "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN",
                "Detroit Pistons": "DET", "Golden State Warriors": "GSW", "Houston Rockets": "HOU", "Indiana Pacers": "IND",
                "Los Angeles Clippers": "LAC", "Los Angeles Lakers": "LAL", "Memphis Grizzlies": "MEM", "Miami Heat": "MIA",
                "Milwaukee Bucks": "MIL", "Minnesota Timberwolves": "MIN", "New Orleans Pelicans": "NOP", "New York Knicks": "NYK",
                "Oklahoma City Thunder": "OKC", "Orlando Magic": "ORL", "Philadelphia 76ers": "PHI", "Phoenix Suns": "PHX",
                "Portland Trail Blazers": "POR", "Sacramento Kings": "SAC", "San Antonio Spurs": "SAS", "Toronto Raptors": "TOR",
                "Utah Jazz": "UTA", "Washington Wizards": "WAS",
                # NHL
                "Anaheim Ducks": "ANA", "Boston Bruins": "BOS", "Buffalo Sabres": "BUF", "Calgary Flames": "CGY",
                "Carolina Hurricanes": "CAR", "Chicago Blackhawks": "CHI", "Colorado Avalanche": "COL", "Columbus Blue Jackets": "CBJ",
                "Dallas Stars": "DAL", "Detroit Red Wings": "DET", "Edmonton Oilers": "EDM", "Florida Panthers": "FLA",
                "Los Angeles Kings": "LAK", "Minnesota Wild": "MIN", "Montreal Canadiens": "MTL", "Montréal Canadiens": "MTL",
                "Nashville Predators": "NSH", "New Jersey Devils": "NJD", "New York Islanders": "NYI", "New York Rangers": "NYR",
                "Ottawa Senators": "OTT", "Philadelphia Flyers": "PHI", "Pittsburgh Penguins": "PIT", "San Jose Sharks": "SJS",
                "Seattle Kraken": "SEA", "St Louis Blues": "STL", "Tampa Bay Lightning": "TBL", "Toronto Maple Leafs": "TOR",
                "Utah Mammoth": "UTA", "Vancouver Canucks": "VAN", "Vegas Golden Knights": "VGK", "Washington Capitals": "WSH",
                "Winnipeg Jets": "WPG",
                # WNBA
                "Las Vegas Aces": "LVA", "Indiana Fever": "IND", "Minnesota Lynx": "MIN", "New York Liberty": "NYL",
                "Atlanta Dream": "ATL", "Washington Mystics": "WAS", "Golden State Valkyries": "GSV", "Dallas Wings": "DAL",
                "Chicago Sky": "CHI", "Connecticut Sun": "CON", "Los Angeles Sparks": "LAS", "Phoenix Mercury": "PHX",
                "Seattle Storm": "SEA",
                # College Schools
                "North Texas": "UNT", "Penn State": "PSU", "Indiana": "IND", "Kentucky": "UK", "Kansas State": "KSU",
                "Northwestern": "NW", "Arizona": "ARIZ", "Georgia": "UGA", "Mississippi State": "MSST", "Mississippi St": "MSST",
                "Fresno State": "FRES", "Louisiana Tech": "LT", "Wake Forest": "WAKE", "North Carolina": "UNC", "NC State": "NCST",
                "Duke": "DUKE", "Notre Dame": "ND", "Ohio State": "OSU", "Michigan State": "MSU", "Michigan St": "MSU",
                "Michigan": "MICH", "Texas": "TEX", "Texas A&M": "TAMU", "Texas Tech": "TTU", "Texas State": "TXST",
                "Oklahoma": "OU", "Oklahoma State": "OKST", "Alabama": "ALA", "Auburn": "AUB", "Clemson": "CLEM",
                "Missouri": "MIZ", "Florida": "FLA", "Florida State": "FSU", "Miami": "MIA", "Tennessee": "TENN",
                "Vanderbilt": "VAN", "South Carolina": "SC", "Ole Miss": "MISS", "Arkansas": "ARK", "Iowa": "IOWA",
                "Iowa State": "ISU", "Wisconsin": "WIS", "Minnesota": "MINN", "Nebraska": "NEB", "Illinois": "ILL",
                "Purdue": "PUR", "Maryland": "MD", "Rutgers": "RUT", "Oregon": "ORE", "Oregon State": "ORST",
                "Washington": "WASH", "Washington State": "WSU", "Colorado": "COLO", "Utah": "UTAH", "Arizona State": "ASU",
                "West Virginia": "WVU", "Cincinnati": "CIN", "Houston": "HOU", "Baylor": "BAY", "Kansas": "KU",
                "Syracuse": "SYR", "Pittsburgh": "PITT", "Louisville": "LOU", "Virginia Tech": "VT", "Virginia": "UVA",
                "Georgia Tech": "GT", "Boston College": "BC", "Boise State": "BSU", "San Diego State": "SDSU",
                "San Diego": "USD", "Colorado State": "CSU", "Air Force": "AF", "Wyoming": "WYO", "New Mexico": "UNM",
                "Utah State": "USU", "San Jose State": "SJSU", "Nevada": "NEV", "Hawaii": "HAW", "Tulane": "TUL",
                "Navy": "NAVY", "Army": "ARMY", "South Florida": "USF", "East Carolina": "ECU", "Charlotte": "CLT",
                "Florida Atlantic": "FAU", "Rice": "RICE", "Temple": "TEM", "Tulsa": "TLSA", "Appalachian State": "APP",
                "James Madison": "JMU", "Coastal Carolina": "CCU", "Georgia Southern": "GASO", "Georgia State": "GAST",
                "Georgia St": "GAST", "Marshall": "MRSH", "Old Dominion": "ODU", "Louisiana": "ULL", "South Alabama": "USA",
                "Troy": "TROY", "Arkansas State": "ARST", "Southern Mississippi": "USM", "UL Monroe": "ULM",
                "Liberty": "LIB", "Western Kentucky": "WKU", "Jacksonville State": "JVST", "Jacksonville St": "JVST",
                "Sam Houston State": "SHSU", "Middle Tennessee": "MTSU", "New Mexico State": "NMSU",
                "Florida International": "FIU", "Kennesaw State": "KENN", "Delaware": "DEL", "Missouri State": "MOST",
                "Northern Illinois": "NIU", "Toledo": "TOL", "UConn": "CONN", "New Hampshire": "UNH", "Seton Hall": "SHU",
                "Saint Peter's": "SPU", "Sacred Heart": "SHU", "Incarnate Word": "UIW", "UMass Lowell": "UML",
                "Central Connecticut St": "CCSU", "Northwestern St": "NWST", "East Texas A&M": "ETAM", "Green Bay": "GB",
                "Cal Poly": "CP", "Le Moyne": "LEM", "McNeese": "MCN", "DePaul": "DEP", "West Georgia": "UWG"
            }
            if name in special:
                return special[name]
            school = get_school_name(name)
            if school in special:
                return special[school]
            clean = re.sub(r"\s*\(.*?\)", "", school).strip()
            words = clean.split()
            if not words:
                return name[:3].upper()
            if len(words) == 1:
                w = re.sub(r"[^A-Za-z0-9]", "", words[0])
                return w.upper() if len(w) <= 4 else w[:3].upper()
            if words[-1].lower() in ("st", "state"):
                if len(words) == 2:
                    return (words[0][:2] + "ST").upper()
                return ("".join(w[0] for w in words[:-1]) + "ST").upper()
            return "".join(w[0] for w in words if w[0].isalnum()).upper()[:4]

        def _parse_liq(v):
            try:
                return round(float(str(v).replace('$', '').replace(',', '').strip()), 2)
            except Exception:
                return 0

        def _find_link(eid, book, m_key_raw, outcome, point):
            return (
                links_map.get((eid, book, m_key_raw, outcome, str(point)))
                or links_map.get((eid, book))
                or ""
            )

        events = {}
        outrights_events = {}
        for row in odds_data_with_liq:
            eid, sport, commence, home, away, book, market, outcome, point, price, _, liq = row
            try:
                price_val = float(price)
            except Exception:
                continue

            row_link = _find_link(eid, book, market, outcome, point)

            if market in ["outrights", "outright"]:
                if eid not in outrights_events:
                    outrights_events[eid] = {
                        "id": eid,
                        "sport": sport,
                        "sport_label": sport_to_label(sport),
                        "tournament": home or sport,
                        "commence_time": commence,
                        "golfers": {}
                    }
                t_ev = outrights_events[eid]
                if outcome not in t_ev["golfers"]:
                    t_ev["golfers"][outcome] = []
                t_ev["golfers"][outcome].append({
                    "book": book,
                    "price": price_val,
                    "liquidity": _parse_liq(liq),
                    "link": row_link
                })
                continue

            if eid not in events:
                events[eid] = {
                    "id": eid,
                    "sport": sport,
                    "sport_label": sport_to_label(sport),
                    "home_team": home,
                    "away_team": away,
                    "home_abbr": get_team_abbr(home),
                    "away_abbr": get_team_abbr(away),
                    "commence_time": commence,
                    "markets": {"h2h": {}, "spreads": {}, "totals": {}}
                }

            ev = events[eid]
            m_key = "h2h" if market in ["h2h", "moneyline", "money"] else ("spreads" if market in ["spreads", "spread"] else ("totals" if market in ["totals", "total"] else None))
            if not m_key: continue

            if book not in ev["markets"][m_key]:
                ev["markets"][m_key][book] = []

            mkt_entry = {
                "outcome": outcome,
                "point": point,
                "price": price_val,
                "liquidity": _parse_liq(liq)
            }
            if row_link:
                mkt_entry["link"] = row_link
            ev["markets"][m_key][book].append(mkt_entry)

        outrights_list = []
        for eid, t_ev in outrights_events.items():
            golfers_out = []
            for g_name, entries in t_ev["golfers"].items():
                best_overall = max(entries, key=lambda x: x["price"])
                retail_entries = [x for x in entries if x["book"].lower() != "novig"]
                novig_entries = [x for x in entries if x["book"].lower() == "novig"]
                best_retail = max(retail_entries, key=lambda x: x["price"]) if retail_entries else best_overall
                best_novig = max(novig_entries, key=lambda x: x["price"]) if novig_entries else None
                books_dict = {}
                books_links = {}
                for x in entries:
                    if x["book"] not in books_dict or x["price"] > books_dict[x["book"]]:
                        books_dict[x["book"]] = x["price"]
                        if x.get("link"):
                            books_links[x["book"]] = x["link"]
                golfers_out.append({
                    "name": g_name,
                    "best_book": best_overall["book"],
                    "best_price": best_overall["price"],
                    "best_liquidity": best_overall["liquidity"],
                    "best_link": best_overall.get("link", ""),
                    "retail_best_book": best_retail["book"],
                    "retail_best_price": best_retail["price"],
                    "retail_best_link": best_retail.get("link", ""),
                    "novig_price": best_novig["price"] if best_novig else None,
                    "novig_liquidity": best_novig["liquidity"] if best_novig else 0,
                    "novig_link": best_novig.get("link", "") if best_novig else "",
                    "books": books_dict,
                    "books_links": books_links
                })
            # Sort from favorite (highest implied prob / lowest American odds) to longshot
            golfers_out.sort(key=lambda g: -american_to_implied(g["retail_best_price"]))
            outrights_list.append({
                "id": eid,
                "sport": t_ev["sport"],
                "sport_label": t_ev["sport_label"],
                "tournament": t_ev["tournament"],
                "commence_time": t_ev["commence_time"],
                "golfers_count": len(golfers_out),
                "golfers": golfers_out
            })
        outrights_list.sort(key=lambda x: x["commence_time"] or "")

        matchups_list = []
        arbs_list = []

        for eid, ev in events.items():
            home = ev["home_team"]
            away = ev["away_team"]

            # Moneyline: Overall, Retail-only, and Novig-only
            best_ml_home, best_ml_away = None, None
            best_retail_ml_home, best_retail_ml_away = None, None
            novig_ml_home, novig_ml_away = None, None

            for book, rows in ev["markets"]["h2h"].items():
                is_novig = (book.lower() == "novig")
                for r in rows:
                    entry = {"book": book, "price": r["price"], "liquidity": r["liquidity"], "link": r.get("link", "")}
                    if r["outcome"] == home:
                        if best_ml_home is None or r["price"] > best_ml_home["price"]:
                            best_ml_home = entry
                        if is_novig:
                            if novig_ml_home is None or r["price"] > novig_ml_home["price"]:
                                novig_ml_home = entry
                        else:
                            if best_retail_ml_home is None or r["price"] > best_retail_ml_home["price"]:
                                best_retail_ml_home = entry
                    elif r["outcome"] == away:
                        if best_ml_away is None or r["price"] > best_ml_away["price"]:
                            best_ml_away = entry
                        if is_novig:
                            if novig_ml_away is None or r["price"] > novig_ml_away["price"]:
                                novig_ml_away = entry
                        else:
                            if best_retail_ml_away is None or r["price"] > best_retail_ml_away["price"]:
                                best_retail_ml_away = entry

            # Moneyline: Overall best
            best_ml_away = novig_ml_away if (novig_ml_away and (not best_retail_ml_away or novig_ml_away["price"] > best_retail_ml_away["price"])) else best_retail_ml_away
            best_ml_home = novig_ml_home if (novig_ml_home and (not best_retail_ml_home or novig_ml_home["price"] > best_retail_ml_home["price"])) else best_retail_ml_home

            # Moneyline Arbs: Novig can only be ONE side of the bet!
            ml_pairs = [
                (best_retail_ml_away, best_retail_ml_home, f"arb_ml_{eid}_ret"),
                (best_retail_ml_away, novig_ml_home, f"arb_ml_{eid}_ret_nov"),
                (novig_ml_away, best_retail_ml_home, f"arb_ml_{eid}_nov_ret")
            ]
            for s_a, s_b, arb_id in ml_pairs:
                if s_a and s_b:
                    tot_imp = american_to_implied(s_a["price"]) + american_to_implied(s_b["price"])
                    if tot_imp < 1.015:
                        roi = round((1.0 - tot_imp) * 100, 2)
                        has_novig = (s_a["book"].lower() == "novig" or s_b["book"].lower() == "novig")
                        imp_a_net = novig_taker_implied(s_a["price"]) if s_a["book"].lower() == "novig" else american_to_implied(s_a["price"])
                        imp_b_net = novig_taker_implied(s_b["price"]) if s_b["book"].lower() == "novig" else american_to_implied(s_b["price"])
                        tot_imp_net = imp_a_net + imp_b_net
                        arbs_list.append({
                            "id": arb_id,
                            "sport": ev["sport_label"],
                            "matchup": f"{away} @ {home}",
                            "market": "Moneyline",
                            "roi": roi,
                            "hold": round(tot_imp * 100, 2),
                            "net_roi_taker": round((1.0 - tot_imp_net) * 100, 2),
                            "net_hold_taker": round(tot_imp_net * 100, 2),
                            "commence_time": ev["commence_time"],
                            "is_novig": has_novig,
                            "side_a": {"name": away, "outcome": f"{away} ML", "book": s_a["book"], "price": s_a["price"], "liquidity": s_a["liquidity"], "link": s_a.get("link", "")},
                            "side_b": {"name": home, "outcome": f"{home} ML", "book": s_b["book"], "price": s_b["price"], "liquidity": s_b["liquidity"], "link": s_b.get("link", "")}
                        })

            # Spreads: Bucket by target home point so away point is strictly opposite (-point)
            spread_buckets = {}
            for book, rows in ev["markets"]["spreads"].items():
                is_novig = (book.lower() == "novig")
                for r in rows:
                    pt = r.get("point")
                    if pt is None or pt == "": continue
                    try:
                        pt_val = float(pt)
                    except Exception:
                        continue
                    is_home = (r["outcome"] == home)
                    target_home_pt = pt_val if is_home else -pt_val
                    if target_home_pt not in spread_buckets:
                        spread_buckets[target_home_pt] = {"retail_home": [], "retail_away": [], "novig_home": [], "novig_away": []}
                    entry = {"book": book, "point": pt_val, "price": r["price"], "liquidity": r["liquidity"], "link": r.get("link", "")}
                    if is_home:
                        if is_novig: spread_buckets[target_home_pt]["novig_home"].append(entry)
                        else: spread_buckets[target_home_pt]["retail_home"].append(entry)
                    else:
                        if is_novig: spread_buckets[target_home_pt]["novig_away"].append(entry)
                        else: spread_buckets[target_home_pt]["retail_away"].append(entry)

            best_spread_home, best_spread_away = None, None
            best_retail_spread_home, best_retail_spread_away = None, None
            novig_spread_home, novig_spread_away = None, None
            lowest_spd_hold = 999.0

            for h_pt, bucket in spread_buckets.items():
                ret_h = max(bucket["retail_home"], key=lambda x: x["price"]) if bucket["retail_home"] else None
                ret_a = max(bucket["retail_away"], key=lambda x: x["price"]) if bucket["retail_away"] else None
                nov_h = max(bucket["novig_home"], key=lambda x: x["price"]) if bucket["novig_home"] else None
                nov_a = max(bucket["novig_away"], key=lambda x: x["price"]) if bucket["novig_away"] else None

                # For matchup display: pick the spread line with the tightest market hold
                cur_best_h = nov_h if (nov_h and (not ret_h or nov_h["price"] > ret_h["price"])) else ret_h
                cur_best_a = nov_a if (nov_a and (not ret_a or nov_a["price"] > ret_a["price"])) else ret_a
                if cur_best_h and cur_best_a:
                    cur_hold = american_to_implied(cur_best_h["price"]) + american_to_implied(cur_best_a["price"])
                    if cur_hold < lowest_spd_hold:
                        lowest_spd_hold = cur_hold
                        best_spread_home = cur_best_h
                        best_spread_away = cur_best_a
                        best_retail_spread_home = ret_h
                        best_retail_spread_away = ret_a
                        novig_spread_home = nov_h
                        novig_spread_away = nov_a

                # Spread Arbs: Novig can only be ONE side of the bet!
                spd_pairs = [
                    (ret_a, ret_h, f"arb_spd_{eid}_{h_pt}_ret"),
                    (ret_a, nov_h, f"arb_spd_{eid}_{h_pt}_ret_nov"),
                    (nov_a, ret_h, f"arb_spd_{eid}_{h_pt}_nov_ret")
                ]
                for s_a, s_b, arb_id in spd_pairs:
                    if s_a and s_b and (round(s_a["point"] + s_b["point"], 2) == 0):
                        tot_imp = american_to_implied(s_a["price"]) + american_to_implied(s_b["price"])
                        if tot_imp < 1.015:
                            roi = round((1.0 - tot_imp) * 100, 2)
                            has_novig = (s_a["book"].lower() == "novig" or s_b["book"].lower() == "novig")
                            imp_a_net = novig_taker_implied(s_a["price"]) if s_a["book"].lower() == "novig" else american_to_implied(s_a["price"])
                            imp_b_net = novig_taker_implied(s_b["price"]) if s_b["book"].lower() == "novig" else american_to_implied(s_b["price"])
                            tot_imp_net = imp_a_net + imp_b_net
                            pt_a_str = f"{s_a['point']:+g}"
                            pt_b_str = f"{s_b['point']:+g}"
                            display_pt = abs(h_pt)
                            arbs_list.append({
                                "id": arb_id,
                                "sport": ev["sport_label"],
                                "matchup": f"{away} @ {home}",
                                "market": f"Spread ({display_pt:g})",
                                "roi": roi,
                                "hold": round(tot_imp * 100, 2),
                                "net_roi_taker": round((1.0 - tot_imp_net) * 100, 2),
                                "net_hold_taker": round(tot_imp_net * 100, 2),
                                "commence_time": ev["commence_time"],
                                "is_novig": has_novig,
                                "side_a": {"name": away, "outcome": f"{away} {pt_a_str}", "book": s_a["book"], "price": s_a["price"], "liquidity": s_a["liquidity"], "link": s_a.get("link", "")},
                                "side_b": {"name": home, "outcome": f"{home} {pt_b_str}", "book": s_b["book"], "price": s_b["price"], "liquidity": s_b["liquidity"], "link": s_b.get("link", "")}
                            })

            # Totals: Bucket by total point
            total_buckets = {}
            for book, rows in ev["markets"]["totals"].items():
                is_novig = (book.lower() == "novig")
                for r in rows:
                    pt = r.get("point")
                    if pt is None or pt == "": continue
                    try:
                        pt_val = float(pt)
                    except Exception:
                        continue
                    if pt_val not in total_buckets:
                        total_buckets[pt_val] = {"retail_over": [], "retail_under": [], "novig_over": [], "novig_under": []}
                    entry = {"book": book, "point": pt_val, "price": r["price"], "liquidity": r["liquidity"], "link": r.get("link", "")}
                    if r["outcome"].lower() == "over":
                        if is_novig: total_buckets[pt_val]["novig_over"].append(entry)
                        else: total_buckets[pt_val]["retail_over"].append(entry)
                    elif r["outcome"].lower() == "under":
                        if is_novig: total_buckets[pt_val]["novig_under"].append(entry)
                        else: total_buckets[pt_val]["retail_under"].append(entry)

            best_total_over, best_total_under = None, None
            best_retail_total_over, best_retail_total_under = None, None
            novig_total_over, novig_total_under = None, None
            lowest_tot_hold = 999.0

            for pt, bucket in total_buckets.items():
                ret_o = max(bucket["retail_over"], key=lambda x: x["price"]) if bucket["retail_over"] else None
                ret_u = max(bucket["retail_under"], key=lambda x: x["price"]) if bucket["retail_under"] else None
                nov_o = max(bucket["novig_over"], key=lambda x: x["price"]) if bucket["novig_over"] else None
                nov_u = max(bucket["novig_under"], key=lambda x: x["price"]) if bucket["novig_under"] else None

                # For matchup display: pick the total line with the tightest market hold
                cur_best_o = nov_o if (nov_o and (not ret_o or nov_o["price"] > ret_o["price"])) else ret_o
                cur_best_u = nov_u if (nov_u and (not ret_u or nov_u["price"] > ret_u["price"])) else ret_u
                if cur_best_o and cur_best_u:
                    cur_hold = american_to_implied(cur_best_o["price"]) + american_to_implied(cur_best_u["price"])
                    if cur_hold < lowest_tot_hold:
                        lowest_tot_hold = cur_hold
                        best_total_over = cur_best_o
                        best_total_under = cur_best_u
                        best_retail_total_over = ret_o
                        best_retail_total_under = ret_u
                        novig_total_over = nov_o
                        novig_total_under = nov_u

                # Total Arbs: Novig can only be ONE side of the bet!
                tot_pairs = [
                    (ret_o, ret_u, f"arb_tot_{eid}_{pt}_ret"),
                    (ret_o, nov_u, f"arb_tot_{eid}_{pt}_ret_nov"),
                    (nov_o, ret_u, f"arb_tot_{eid}_{pt}_nov_ret")
                ]
                for s_a, s_b, arb_id in tot_pairs:
                    if s_a and s_b:
                        tot_imp = american_to_implied(s_a["price"]) + american_to_implied(s_b["price"])
                        if tot_imp < 1.015:
                            roi = round((1.0 - tot_imp) * 100, 2)
                            has_novig = (s_a["book"].lower() == "novig" or s_b["book"].lower() == "novig")
                            imp_a_net = novig_taker_implied(s_a["price"]) if s_a["book"].lower() == "novig" else american_to_implied(s_a["price"])
                            imp_b_net = novig_taker_implied(s_b["price"]) if s_b["book"].lower() == "novig" else american_to_implied(s_b["price"])
                            tot_imp_net = imp_a_net + imp_b_net
                            arbs_list.append({
                                "id": arb_id,
                                "sport": ev["sport_label"],
                                "matchup": f"{away} @ {home}",
                                "market": f"Total ({pt:g})",
                                "roi": roi,
                                "hold": round(tot_imp * 100, 2),
                                "net_roi_taker": round((1.0 - tot_imp_net) * 100, 2),
                                "net_hold_taker": round(tot_imp_net * 100, 2),
                                "commence_time": ev["commence_time"],
                                "is_novig": has_novig,
                                "side_a": {"name": "Over", "outcome": f"Over {pt:g}", "book": s_a["book"], "price": s_a["price"], "liquidity": s_a["liquidity"], "link": s_a.get("link", "")},
                                "side_b": {"name": "Under", "outcome": f"Under {pt:g}", "book": s_b["book"], "price": s_b["price"], "liquidity": s_b["liquidity"], "link": s_b.get("link", "")}
                            })

            # Fallback if no spread/total found for matchup
            if not best_retail_spread_home and ret_h: best_retail_spread_home = ret_h
            if not best_retail_spread_away and ret_a: best_retail_spread_away = ret_a
            if not best_retail_total_over and ret_o: best_retail_total_over = ret_o
            if not best_retail_total_under and ret_u: best_retail_total_under = ret_u

            matchups_list.append({
                "id": eid,
                "sport": ev["sport"],
                "sport_label": ev["sport_label"],
                "home_team": home,
                "away_team": away,
                "home_abbr": ev["home_abbr"],
                "away_abbr": ev["away_abbr"],
                "commence_time": ev["commence_time"],
                "best_lines": {
                    "h2h_away": best_ml_away,
                    "h2h_home": best_ml_home,
                    "spread_away": best_spread_away,
                    "spread_home": best_spread_home,
                    "total_over": best_total_over,
                    "total_under": best_total_under,
                    "retail_h2h_away": best_retail_ml_away or best_ml_away,
                    "retail_h2h_home": best_retail_ml_home or best_ml_home,
                    "retail_spread_away": best_retail_spread_away or best_spread_away,
                    "retail_spread_home": best_retail_spread_home or best_spread_home,
                    "retail_total_over": best_retail_total_over or best_total_over,
                    "retail_total_under": best_retail_total_under or best_total_under,
                    "novig_h2h_away": novig_ml_away,
                    "novig_h2h_home": novig_ml_home,
                    "novig_spread_away": novig_spread_away,
                    "novig_spread_home": novig_spread_home,
                    "novig_total_over": novig_total_over,
                    "novig_total_under": novig_total_under
                },
                "all_markets": ev["markets"]
            })

        matchups_list.sort(key=lambda x: x["commence_time"])
        arbs_list.sort(key=lambda x: x["roi"], reverse=True)

        # Props
        props_list = []
        if props_data:
            df_p = pd.DataFrame(props_data, columns=["eid", "sport", "commence", "matchup", "player", "market", "outcome", "line", "book", "price", "update"])
            for (player, market, matchup), grp in df_p.groupby(["player", "market", "matchup"]):
                lines_by_book = []
                distinct_lines = set()
                for _, r in grp.iterrows():
                    try:
                        pval = float(r["price"])
                    except Exception:
                        continue
                    pt = r["line"]
                    if pt != '' and pt is not None:
                        distinct_lines.add(float(pt))
                    p_link = (
                        prop_links_map.get((r["eid"], r["book"], r["market"], r["player"], r["outcome"], str(pt)))
                        or prop_links_map.get((r["eid"], r["book"]))
                        or ""
                    )
                    lines_by_book.append({"book": r["book"], "outcome": r["outcome"], "line": float(pt) if pt != '' and pt is not None else None, "price": pval, "link": p_link})

                disc_note = f"{round(max(distinct_lines) - min(distinct_lines), 1)} line gap ({min(distinct_lines)} to {max(distinct_lines)})" if len(distinct_lines) > 1 and max(distinct_lines) > min(distinct_lines) else ""
                overs = [l for l in lines_by_book if str(l["outcome"]).lower() == "over"]
                unders = [l for l in lines_by_book if str(l["outcome"]).lower() == "under"]
                yes_tds = [l for l in lines_by_book if str(l["outcome"]).lower() in ["yes", "anytime touchdown"]]

                props_list.append({
                    "player": player,
                    "market": market,
                    "matchup": matchup,
                    "best_over": max(overs, key=lambda x: x["price"]) if overs else None,
                    "best_under": max(unders, key=lambda x: x["price"]) if unders else None,
                    "best_yes": max(yes_tds, key=lambda x: x["price"]) if yes_tds else None,
                    "discrepancy": disc_note,
                    "all_lines": lines_by_book
                })
        elif existing_props:
            props_list = existing_props

        all_sport_labels = set(m["sport_label"] for m in matchups_list) | set(o["sport_label"] for o in outrights_list)
        output = {
            "updated_at": get_eastern_now().strftime("%Y-%m-%d %I:%M:%S %p ET"),
            "sports_count": len(all_sport_labels),
            "matchups_count": len(matchups_list),
            "outrights_count": len(outrights_list),
            "arbs_count": len(arbs_list),
            "props_count": len(props_list),
            "matchups": matchups_list,
            "outrights": outrights_list,
            "arbs": arbs_list,
            "props": props_list
        }
        if output_path:
            out_dir = os.path.dirname(os.path.abspath(output_path))
            if out_dir and not os.path.exists(out_dir):
                os.makedirs(out_dir, exist_ok=True)
            tmp_path = f"{output_path}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(output, f, indent=2)
            os.replace(tmp_path, output_path)
            print(f"Exported {output_path} ({len(matchups_list)} matchups, {len(outrights_list)} outrights, {len(arbs_list)} arbs, {len(props_list)} props).")
        return output
    except Exception as e:
        print(f"Warning: Could not export mobile_data.json: {e}")
        return None

def _write_sheets_tabs(sheet, settings_sheet, data_sheet, depth_sheet, depth_data, odds_data, odds_data_with_liquidity, fetch_props, props_data):
    """Writes refreshed depth, odds, and props tabs back to Google Sheets."""
    try:
        if depth_data:
            print(f"Writing {len(depth_data)} rows of depth levels to 'Novig Market Depth' tab...")
            depth_sheet.clear()
            depth_headers = [
                "Event Name", "Sport", "Market Type", "Outcome Name", "Line",
                "Side", "Odds", "Max Bet Size (Liquidity)", "Depth Level", "Outcome Class"
            ]
            depth_sheet.update(range_name="A1", values=[depth_headers] + depth_data)

        print(f"Writing {len(odds_data_with_liquidity)} rows of odds with matched liquidity to 'Odds Data' tab...")
        data_sheet.clear_basic_filter()
        data_sheet.clear()

        headers = [
            "Event ID", "Sport", "Commence Time (ET)", "Home Team", "Away Team",
            "Bookmaker", "Market", "Outcome", "Point", "Price", "Last Update (ET)",
            "Liquidity (USD)"
        ]

        if odds_data_with_liquidity:
            total_odds_rows = len(odds_data_with_liquidity) + 1
            if data_sheet.row_count < total_odds_rows:
                data_sheet.resize(rows=total_odds_rows + 200, cols=max(15, data_sheet.col_count))
            data_sheet.update(range_name="A1", values=[headers] + odds_data_with_liquidity)
        else:
            data_sheet.update(range_name="A1", values=[headers])

        if fetch_props:
            try:
                props_sheet = sheet.worksheet("Player Props Data")
            except gspread.exceptions.WorksheetNotFound:
                props_sheet = sheet.add_worksheet(title="Player Props Data", rows=max(5000, len(props_data) + 500), cols=15)

            print(f"Writing {len(props_data)} rows of player props to 'Player Props Data' tab...")
            props_sheet.clear_basic_filter()
            props_sheet.clear()

            props_headers = [
                "Event ID", "Sport", "Commence Time (ET)", "Matchup",
                "Player Name", "Prop Market", "Outcome", "Line",
                "Bookmaker", "Price", "Last Update (ET)"
            ]

            if props_data:
                all_props = [props_headers] + props_data
                if props_sheet.row_count < len(all_props):
                    props_sheet.resize(rows=len(all_props) + 500, cols=max(15, props_sheet.col_count))
                chunk_size = 2000
                for i in range(0, len(all_props), chunk_size):
                    chunk = all_props[i:i + chunk_size]
                    props_sheet.update(range_name=f"A{i + 1}", values=chunk)
            else:
                props_sheet.update(range_name="A1", values=[props_headers])

        status_summary = f"Odds refresh complete. Updated {len(odds_data)} game lines"
        if fetch_props:
            status_summary += f" & {len(props_data)} player props."
        else:
            status_summary += "."
        update_status(settings_sheet, status_summary)
    except Exception as e:
        print(f"Warning: Background Google Sheets write failed: {e}")


def run_refresh(write_sheets=True, write_sheets_async=False, output_path="mobile_data.json", skip_props=False, existing_props=None):
    print(f"[{get_eastern_now().strftime('%I:%M:%S %p ET')}] Connecting to Google Sheets...")
    sheet = get_google_sheet()

    settings_sheet = sheet.worksheet("Settings")
    data_sheet = sheet.worksheet("Odds Data")
    depth_sheet = sheet.worksheet("Novig Market Depth")

    if not write_sheets_async:
        ensure_settings_rows(settings_sheet)

    print("Reading settings configuration...")
    settings = read_settings(settings_sheet)

    api_key = settings.get("The Odds API Key", "").strip()
    odds_format = settings.get("Odds Format (american or decimal)", "american").strip()
    fetch_props = settings.get("Fetch Player Props", True)
    props_horizon = float(settings.get("Props Time Horizon (Hours)", 36))

    if not api_key:
        print("Error: The Odds API Key is missing in sheet cell B2.")
        update_status(settings_sheet, "Error: Missing The Odds API Key.")
        raise RuntimeError("Missing The Odds API Key in Google Sheet cell B2.")

    # Get active sports from checkbox toggles
    sports = []
    sport_keys = [
        "NFL (americanfootball_nfl)", "NCAAF (americanfootball_ncaaf)",
        "NBA (basketball_nba)", "NCAAB (basketball_ncaab)",
        "WNBA (basketball_wnba)", "NCAAW Basketball (basketball_wncaab)",
        "MLB (baseball_mlb)", "NHL (icehockey_nhl)"
    ]
    for key in sport_keys:
        if settings.get(key) is True:
            sport_code = key.split("(")[1].split(")")[0]
            sports.append(sport_code)

    # Include tennis dynamically
    if settings.get("Tennis (all active tournaments)") is True:
        print("Scanning active tennis tournament keys...")
        active_tennis = get_active_tennis_sports(api_key)
        sports.extend(active_tennis)

    # Include golf dynamically (default True if newly added)
    golf_enabled = settings.get("Golf (all active tournaments & matches)", True) is True
    if golf_enabled:
        print("Scanning active golf tournament & match keys...")
        active_golf = get_active_golf_sports(api_key)
        sports.extend(active_golf)

    # Get bookmakers
    bookmakers = []
    books_keys = [
        ("Include Novig (Exchange)", "novig"),
        ("Include DraftKings", "draftkings"),
        ("Include FanDuel", "fanduel"),
        ("Include BetMGM", "betmgm"),
        ("Include Caesars (Requires Paid API Tier)", "williamhill_us"),
        ("Include Fanatics (Requires Paid API Tier)", "fanatics"),
        ("Include BetRivers", "betrivers")
    ]
    for key, code in books_keys:
        if settings.get(key) is True:
            bookmakers.append(code)

    if not sports:
        update_status(settings_sheet, "Error: No sports selected.")
        raise RuntimeError("No sports selected in Google Sheet Settings.")

    if not bookmakers:
        update_status(settings_sheet, "Error: No bookmakers selected.")
        raise RuntimeError("No bookmakers selected in Google Sheet Settings.")

    # 1. Fetch standard odds
    if write_sheets and not write_sheets_async:
        update_status(settings_sheet, "Refreshing standard odds...")
    odds_data, events_by_sport, links_map = fetch_odds_api(api_key, sports, bookmakers, odds_format)

    # 2. Fetch Novig GQL Depth if enabled
    depth_data = []
    if "novig" in bookmakers:
        if write_sheets and not write_sheets_async:
            update_status(settings_sheet, "Refreshing Novig order book depth...")

        novig_leagues = []
        for sport in sports:
            mapped = map_sport_to_novig_league(sport)
            novig_leagues.extend(mapped)
        if golf_enabled:
            novig_leagues.extend(["PGA", "GOLF", "LIV"])
        novig_leagues = list(set(novig_leagues))

        if novig_leagues:
            depth_data = fetch_novig_depth(novig_leagues, odds_format, odds_data)

    # Match and embed Novig liquidity directly into the standard Odds Data rows,
    # and synthesize missing Novig rows directly from Novig GQL depth if The Odds API omitted them.
    odds_data_with_liquidity = []
    novig_existing = set()

    for row in odds_data:
        bookmaker = row[5]
        liquidity = ""

        if bookmaker.lower() == "novig":
            home_team = row[3]
            away_team = row[4]
            market_key = row[6]
            outcome_name = row[7]
            point = row[8]

            n_odds, liquidity = find_novig_quote(home_team, away_team, market_key, outcome_name, point, depth_data)
            if n_odds is None and depth_data:
                continue

            if n_odds:
                row[9] = n_odds
            novig_existing.add((row[0], row[6], row[7], str(row[8])))

        row_copy = list(row)
        row_copy.append(liquidity)
        odds_data_with_liquidity.append(row_copy)

    # Synthesize missing Novig rows if Novig was selected
    if "novig" in bookmakers and depth_data:
        update_time = get_eastern_now().strftime("%Y-%m-%d %I:%M:%S %p")

        outcomes_by_game = {}
        for row in odds_data:
            eid, sport_title, formatted_commence, home_team, away_team, book_title, market_key, name, point, price, formatted_update = row
            key = (eid, market_key, name, str(point))
            if key not in novig_existing and key not in outcomes_by_game:
                outcomes_by_game[key] = (eid, sport_title, formatted_commence, home_team, away_team, market_key, name, point)

        synthesized_count = 0
        for key, meta in outcomes_by_game.items():
            eid, sport_title, formatted_commence, home_team, away_team, market_key, name, point = meta
            n_odds, n_liq = find_novig_quote(home_team, away_team, market_key, name, point, depth_data)
            if n_odds is not None:
                synthesized_row = [
                    eid, sport_title, formatted_commence, home_team, away_team,
                    "Novig", market_key, name, point, n_odds, update_time, n_liq
                ]
                odds_data_with_liquidity.append(synthesized_row)
                synthesized_count += 1

        print(f"Synthesized {synthesized_count} missing Novig rows directly from Novig GraphQL depth.")

    # 3. Fetch Player Props if enabled (and not skipped for lines-only refreshes)
    effective_fetch_props = False if skip_props else fetch_props
    props_data = []
    prop_links_map = {}
    if effective_fetch_props:
        allowed_prop_sports = []
        for label, sport_code, _ in PROPS_SPORT_CONFIG:
            if settings.get(label) is True:
                allowed_prop_sports.append(sport_code)

        if not allowed_prop_sports:
            allowed_prop_sports = [s for s in sports if s in PROP_MARKETS]

        print(f"Player props active sports: {allowed_prop_sports}")
        if write_sheets and not write_sheets_async:
            update_status(settings_sheet, "Refreshing player props...")
        props_data, prop_links_map = fetch_player_props(api_key, events_by_sport, bookmakers, odds_format, props_horizon, allowed_prop_sports)
    elif skip_props:
        print("Skipping player props (lines-only refresh); preserving existing props.")
        if existing_props is None and output_path and os.path.exists(output_path):
            try:
                with open(output_path, "r", encoding="utf-8") as ef:
                    existing_props = json.load(ef).get("props", [])
            except Exception:
                existing_props = None

    # Export mobile-ready JSON bundle immediately so API callers get fresh lines fast
    output = export_mobile_data(
        odds_data_with_liquidity,
        props_data,
        links_map,
        prop_links_map,
        output_path=output_path,
        existing_props=existing_props,
    )

    if write_sheets:
        if write_sheets_async:
            t = threading.Thread(
                target=_write_sheets_tabs,
                args=(sheet, settings_sheet, data_sheet, depth_sheet, depth_data, odds_data, odds_data_with_liquidity, effective_fetch_props, props_data),
                daemon=True,
            )
            t.start()
        else:
            _write_sheets_tabs(sheet, settings_sheet, data_sheet, depth_sheet, depth_data, odds_data, odds_data_with_liquidity, effective_fetch_props, props_data)

    print(f"[{get_eastern_now().strftime('%I:%M:%S %p ET')}] Done!")
    return output


def main():
    parser = argparse.ArgumentParser(description="Refresh sportsbook & Novig odds")
    parser.add_argument("--fast", action="store_true", help="Write mobile_data.json immediately and update Google Sheets asynchronously")
    parser.add_argument("--no-sheets", action="store_true", help="Skip writing back to Google Sheets tabs")
    parser.add_argument("--skip-props", action="store_true", help="Skip player props fetch (lines-only refresh; preserves existing props)")
    parser.add_argument("--output", default="mobile_data.json", help="Output path for mobile_data.json")
    args = parser.parse_args()
    run_refresh(
        write_sheets=not args.no_sheets,
        write_sheets_async=args.fast,
        output_path=args.output,
        skip_props=args.skip_props,
    )


if __name__ == "__main__":
    main()











