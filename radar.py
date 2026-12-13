#!/usr/bin/env python3
"""
Radar Scénario
==============
Scanne la grille Pickx (XMLTV) et repère les œuvres écrites par les
auteurs suivis. Pickx ne donne pas les scénaristes : on compare donc les
titres de la grille aux filmographies de oeuvres.json (tirées de Wikidata).

Comparaison des titres « souple » : sans accents, sans ponctuation, sans
majuscules, sans article de tête (le, la, les, l', un, une, the, a, an).

Confirmation par l'année :
  - film dont l'année est connue des deux côtés : écart d'un an maximum,
    sinon on écarte (Sabrina 1954 ≠ Sabrina 1995) ;
  - année absente d'un côté : on garde, marqué « à vérifier » ;
  - séries : pas de contrôle d'année (Pickx donne celle de l'épisode).

Usage :
    python3 radar.py --source /tmp/pickx_guide.xml
"""

import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

CHANNEL_NAMES = {
    "TF1.fr@HD": "TF1",
    "France2.fr@HD": "France 2",
    "France3.fr@HD": "France 3",
    "France4.fr@HD": "France 4",
    "France5.fr@HD": "France 5",
    "arte.fr@HD": "Arte",
    "TV5MondeFranceBelgiumSwitzerlandMonaco.fr@HD": "TV5 Monde",
    "Action.fr@HD": "Action",
    "LaUne.be@HD": "La Une",
    "LaTrois.be@HD": "La Trois",
    "Tipik.be@HD": "Tipik",
    "RTLTVI.be@HD": "RTL TVI",
    "AB3.be@HD": "AB3",
    "VRT1.be@HD": "VRT 1",
    "VRTCanvas.be@HD": "VRT Canvas",
    "VTM.be@HD": "VTM",
    "VTM2.be@HD": "VTM 2",
    "VTM3.be@HD": "VTM 3",
    "VTM4.be@HD": "VTM 4",
    "BBCOne.uk@HD": "BBC One",
    "BBCTwo.uk@HD": "BBC Two",
    "Rai1.it@HD": "RAI Uno",
    "Rai2.it@HD": "RAI Due",
    "Rai3.it@HD": "RAI Tre",
    "TVEInternacionalEuropeAsia.es@HD": "TVE International",
}

ARTICLES = ("le ", "la ", "les ", "l ", "un ", "une ", "the ", "a ", "an ")
SERIES = ("série", "mini-série")
TITRE_MINI = 4  # un titre normalisé plus court est trop ambigu (« Ça », « Up »…)


def normalise(titre):
    s = unicodedata.normalize("NFD", titre or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").lower()
    s = s.replace("œ", "oe").replace("æ", "ae").replace("&", " et ")
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    # Article rejeté en fin de titre : « Tontons flingueurs (Les) »
    for art in ARTICLES:
        if s.endswith(" " + art.strip()):
            s = s[: -len(art.strip())].strip()
            break
    for art in ARTICLES:
        if s.startswith(art):
            s = s[len(art):]
            break
    return s


def charger_index(path):
    """oeuvres.json → {titre normalisé: [(auteur, œuvre), …]}."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    index, auteurs = {}, []
    for a in data.get("auteurs", []):
        auteurs.append(a["nom"])
        for o in a.get("oeuvres", []):
            for t in o.get("titres", []):
                cle = normalise(t)
                if len(cle) >= TITRE_MINI:
                    lst = index.setdefault(cle, [])
                    if (a["nom"], o) not in lst:
                        lst.append((a["nom"], o))
    return index, auteurs


def texte(prog, balise):
    el = prog.find(balise)
    return (el.text or "").strip() if el is not None and el.text else ""


def credits(prog, balise):
    noms = []
    c = prog.find("credits")
    if c is not None:
        for el in c.findall(balise):
            noms += [n.strip() for n in (el.text or "").split(",") if n.strip()]
    return noms


def parse_datetime(dt_string):
    """Date XMLTV ('20260613210000 +0000') → ISO."""
    try:
        parts = dt_string.split()
        dt = datetime.strptime(parts[0][:14], "%Y%m%d%H%M%S")
        if len(parts) > 1:
            tz = parts[1]
            sign = 1 if tz[0] == "+" else -1
            offset = sign * (int(tz[1:3]) * 60 + int(tz[3:5]))
            dt = dt.replace(tzinfo=timezone(timedelta(minutes=offset)))
        else:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except (ValueError, IndexError, AttributeError):
        return None


def verdict(oeuvre, annee_grille):
    """'sûr', 'à vérifier' ou None (écarté)."""
    if oeuvre.get("type") in SERIES:
        return "sûr"
    annee = oeuvre.get("annee")
    if annee and annee_grille:
        return "sûr" if abs(annee - annee_grille) <= 1 else None
    return "à vérifier"


def extraire(xml_path, index):
    root = ET.parse(xml_path).getroot()
    matches, total = [], 0
    for prog in root.findall("programme"):
        total += 1
        titre = texte(prog, "title")
        candidats = index.get(normalise(titre))
        if not candidats:
            continue
        an = texte(prog, "date")
        annee_grille = int(an[:4]) if an[:4].isdigit() else None

        retenus = []
        for auteur, o in candidats:
            v = verdict(o, annee_grille)
            if v:
                retenus.append((auteur, o, v))
        if not retenus:
            continue

        auteurs = []
        for auteur, o, _ in retenus:
            if auteur not in auteurs:
                auteurs.append(auteur)
        _, oeuvre, _ = retenus[0]
        certitude = "sûr" if any(v == "sûr" for *_, v in retenus) else "à vérifier"
        channel_id = prog.get("channel", "")
        matches.append({
            "start": parse_datetime(prog.get("start", "")),
            "stop": parse_datetime(prog.get("stop", "")),
            "channel": CHANNEL_NAMES.get(channel_id, channel_id),
            "title": titre,
            "subtitle": texte(prog, "sub-title"),
            "year": annee_grille,
            "matched_author": auteurs[0],
            "authors": auteurs,
            "roles": sorted({r for a, o, _ in retenus for r in o.get("roles", [])}),
            "work_type": oeuvre.get("type"),
            "work_year": oeuvre.get("annee"),
            "wikidata": oeuvre.get("wikidata"),
            "certainty": certitude,
            "directors": credits(prog, "director"),
            "actors": credits(prog, "actor"),
            "description": texte(prog, "desc"),
            "category": texte(prog, "category"),
        })

    print(f"Total programmes analysés : {total}", file=sys.stderr)
    print(f"Matches : {len(matches)} (dont {sum(m['certainty'] == 'à vérifier' for m in matches)} à vérifier)",
          file=sys.stderr)

    vus, dedup = set(), []
    for m in matches:
        cle = (m["title"], m["start"], m["channel"])
        if cle not in vus:
            vus.add(cle)
            dedup.append(m)
    dedup.sort(key=lambda m: m["start"] or "")
    return dedup


def main():
    ap = argparse.ArgumentParser(description="Radar Scénario - repère les œuvres des auteurs suivis")
    ap.add_argument("--source", default="/tmp/pickx_guide.xml")
    ap.add_argument("--oeuvres", default="oeuvres.json")
    ap.add_argument("--output", default="radar.json")
    args = ap.parse_args()

    index, auteurs = charger_index(args.oeuvres)
    print(f"Auteurs : {len(auteurs)} · titres indexés : {len(index)}", file=sys.stderr)
    matches = extraire(args.source, index)

    dates = [m["start"][:10] for m in matches if m["start"]]
    today = datetime.now(timezone.utc).date().isoformat()
    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "window_start": min(dates) if dates else today,
        "window_end": max(dates) if dates else today,
        "source": "Pickx (grille) + Wikidata (filmographies)",
        "watchlist_size": len(auteurs),
        "watchlist": auteurs,
        "count": len(matches),
        "programmes": matches,
    }
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"radar.json écrit : {len(matches)} programmes", file=sys.stderr)


if __name__ == "__main__":
    main()
