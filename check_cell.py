"""Controlla il canale e, se sono passati 35 minuti senza un "checked", manda l'avviso "Cell Check Required"."""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

API = os.getenv("DISCORD_API") or "https://discord.com/api/v10"
# toglie spazi e a capo finiti per sbaglio nei secret quando sono stati incollati
TOKEN = "".join(os.environ["DISCORD_BOT_TOKEN"].split())
CHANNEL = "".join(os.environ["CHANNEL_ID"].split())
MODE = os.getenv("MODE") or "normale"  # solo_lettura | messaggio_di_test | normale
WAIT = timedelta(minutes=int(os.getenv("WAIT_MINUTES") or 35))
SLACK = timedelta(minutes=int(os.getenv("SLACK_MINUTES") or 2))  # tolleranza tra un avviso e il successivo
MAX_PAGES = 10  # al massimo 1000 messaggi a ritroso
TITLE = "Cell Check Required"
# "checked" da solo (anche con ! intorno) oppure "! checked !" dentro una frase
CHECK_ONLY = re.compile(r"^\W*checked\W*$", re.I)
CHECK_BANG = re.compile(r"!\s*checked\s*!", re.I)


def is_check(content):
    return bool(CHECK_ONLY.match(content.strip()) or CHECK_BANG.search(content))


def call(method, path, body=None):
    for _ in range(3):
        req = urllib.request.Request(
            API + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": "Bot " + TOKEN,
                "Content-Type": "application/json",
                "User-Agent": "DiscordBot (cell-check, 1.0)",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            if e.code == 429:
                time.sleep(min(float(json.loads(text).get("retry_after", 2)), 10))
                continue
            sys.exit(f"Discord ha risposto {e.code} a {method} {path}: {text[:300]}")
    sys.exit("Troppe richieste a Discord, riprovo al prossimo giro")


def scan(me_id):
    """Dal messaggio più recente a ritroso: ultimo avviso del bot e ultimo check di una persona.

    Si ferma al primo check trovato (gli avvisi più vecchi non servono).
    Ritorna (quando_avviso, (quando_check, id_autore)) con None dove non trovato.
    """
    alert = check = None
    before, human_text, human_empty = None, False, 0
    for _ in range(MAX_PAGES):
        msgs = call("GET", f"/channels/{CHANNEL}/messages?limit=100" + (f"&before={before}" if before else ""))
        if not msgs:
            break
        for m in msgs:
            when = datetime.fromisoformat(m["timestamp"])
            content = m.get("content") or ""
            is_bot = m["author"].get("bot") or m.get("webhook_id")
            if m["author"]["id"] == me_id:
                ours = any(e.get("title") == TITLE for e in m.get("embeds") or [])
                if alert is None and ours and not content.startswith("[TEST]"):
                    alert = when
            elif not is_bot:
                if content:
                    human_text = True
                    if is_check(content):
                        check = (when, m["author"]["id"])
                        break
                elif not (m.get("attachments") or m.get("embeds") or m.get("sticker_items")):
                    human_empty += 1
        if check:
            break
        before = msgs[-1]["id"]
    if human_empty and not human_text:
        sys.exit(
            "Vedo messaggi di persone ma senza testo: probabilmente nel portale Discord manca "
            "'Message Content Intent' per il bot. Non mando nulla per non sbagliare."
        )
    return alert, check


def alert_body(check, due_at, content, everyone):
    unix = lambda d: int(d.timestamp())
    last = f"<t:{unix(check[0])}:F>" if check else "none found"
    by = f"<@{check[1]}>" if check else "none found"
    description = (
        "**The 35-minute check window has closed.**\n\n"
        f"**Last check:** {last}\n"
        f"**Checked by:** {by}\n"
        f"**Was due:** <t:{unix(due_at)}:R>\n\n"
        "Complete a check now, then send `checked` in this channel."
    )
    return {
        "content": content,
        "embeds": [{
            "title": TITLE,
            "description": description,
            "color": 0xE67E22,
            "footer": {"text": "This alert is sent once per missed 35-minute check."},
        }],
        "allowed_mentions": {"parse": ["everyone"] if everyone else []},
    }


def main():
    me = call("GET", "/users/@me")
    now = datetime.now(timezone.utc)
    alert, check = scan(me["id"])
    check_time = check[0] if check else None
    ref = max((t for t in (alert, check_time) if t), default=None)
    if ref is None:
        due, due_at = True, now
        print("Nessun check né avviso trovati nel canale")
    else:
        kind = "avviso" if alert and (check_time is None or alert > check_time) else "check"
        age = now - ref
        due = age >= (WAIT - SLACK if kind == "avviso" else WAIT)
        due_at = min(ref + WAIT, now)
        print(f"Ultimo riferimento: {kind}, {int(age.total_seconds() // 60)} minuti fa")
    print("Avviso dovuto:", "SI" if due else "no")
    if MODE == "solo_lettura":
        print("Modalità solo lettura: non invio nulla")
    elif MODE == "messaggio_di_test":
        call("POST", f"/channels/{CHANNEL}/messages",
             alert_body(check, due_at, "[TEST] anteprima dell'avviso, nessun ping", everyone=False))
        print("Inviato il messaggio di test")
    elif due:
        call("POST", f"/channels/{CHANNEL}/messages", alert_body(check, due_at, "@everyone", everyone=True))
        print("Inviato l'avviso con @everyone")


if __name__ == "__main__":
    main()
