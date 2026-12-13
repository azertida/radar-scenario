#!/usr/bin/env python3
"""
Radar Scénario — filmographies depuis Wikidata
==============================================
Pour chaque auteur de watchlist.json, récupère sur Wikidata les œuvres
(films, téléfilms, séries) dont il ou elle est :
  - scénariste (P58)        → rôle « scénario »
  - créateur/créatrice (P170) → rôle « création » (séries surtout)

Pickx ne donne pas les scénaristes : c'est ce fichier qui permet au radar
de reconnaître les œuvres dans la grille, par leur titre (et l'année).

Chaque œuvre garde tous ses titres utiles : français, anglais, titre
original, et les autres titres connus en français et en anglais
(« Certains l'aiment chaud », « Some Like It Hot »…).

Auteur sans identifiant Wikidata dans watchlist.json : le script le
cherche par son nom et retient le premier résultat décrit comme
scénariste/dialoguiste/réalisateur. Il l'écrit dans le journal :
recopie l'identifiant dans watchlist.json pour figer le choix.

Garde-fou : si Wikidata ne répond pas ou si un auteur revient sans
aucune œuvre, on garde ses œuvres de la version précédente.

Bibliothèque standard uniquement.
Usage : python3 oeuvres.py [--watchlist watchlist.json] [--output oeuvres.json]
"""

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

SPARQL = "https://query.wikidata.org/sparql"
API = "https://www.wikidata.org/w/api.php"
HEADERS = {
    "User-Agent": "radar-scenario/1.0 (https://github.com/azertida/radar-scenario)",
    "Accept": "application/sparql-results+json",
}

# Types d'œuvres retenus : ces types et tous leurs sous-types
# (sitcom, série comique, film noir, téléfilm…). Les épisodes n'en font pas partie.
TYPES = {
    "Q11424": "film",
    "Q5398426": "série",
}

MOTS_METIER = ("scénar", "dialog", "screenwriter", "writer", "réalisat", "cinéaste",
               "film director", "filmmaker")


def http_json(url, params, tentatives=3):
    url = f"{url}?{urllib.parse.urlencode(params)}"
    erreur = None
    for essai in range(1, tentatives + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            erreur = e
            print(f"   ⚠️  essai {essai}/{tentatives} : {e}", file=sys.stderr)
            time.sleep(3 * essai)
    raise RuntimeError(erreur)


def chercher_qid(nom):
    """Trouve l'identifiant Wikidata d'un auteur à partir de son nom."""
    data = http_json(API, {
        "action": "wbsearchentities", "search": nom, "language": "fr",
        "uselang": "fr", "type": "item", "limit": 7, "format": "json",
    })
    resultats = data.get("search") or []
    for r in resultats:
        desc = (r.get("description") or "").lower()
        if any(m in desc for m in MOTS_METIER):
            print(f"   🔎 {nom} → {r['id']} ({r.get('description', '')})", file=sys.stderr)
            return r["id"]
    print(f"   ✗ {nom} : aucun résultat décrit comme scénariste/réalisateur", file=sys.stderr)
    for r in resultats[:3]:
        print(f"      candidat : {r['id']} ({r.get('description', '')})", file=sys.stderr)
    return None


REQUETE = """
SELECT ?oeuvre ?type ?role ?fr ?en ?orig ?annee
       (GROUP_CONCAT(DISTINCT ?alt; separator="|") AS ?alts)
WHERE {
  { ?oeuvre wdt:P58 wd:%(qid)s . BIND("scénario" AS ?role) }
  UNION
  { ?oeuvre wdt:P170 wd:%(qid)s . BIND("création" AS ?role) }
  ?oeuvre wdt:P31/wdt:P279* ?type .
  VALUES ?type { %(types)s }
  OPTIONAL { ?oeuvre rdfs:label ?fr . FILTER(LANG(?fr) = "fr") }
  OPTIONAL { ?oeuvre rdfs:label ?en . FILTER(LANG(?en) = "en") }
  OPTIONAL { ?oeuvre wdt:P1476 ?orig . }
  OPTIONAL { ?oeuvre wdt:P577 ?date . BIND(YEAR(?date) AS ?annee) }
  OPTIONAL { ?oeuvre skos:altLabel ?alt . FILTER(LANG(?alt) IN ("fr", "en")) }
}
GROUP BY ?oeuvre ?type ?role ?fr ?en ?orig ?annee
"""


def filmographie(qid):
    """Œuvres d'un auteur : liste de dicts {wikidata, type, roles, titres, annee}."""
    types = " ".join(f"wd:{t}" for t in TYPES)
    data = http_json(SPARQL, {"query": REQUETE % {"qid": qid, "types": types}, "format": "json"})
    oeuvres = {}
    for b in data["results"]["bindings"]:
        v = lambda k: b.get(k, {}).get("value")
        oid = v("oeuvre").rsplit("/", 1)[-1]
        genre = TYPES.get(v("type").rsplit("/", 1)[-1], "film")
        o = oeuvres.setdefault(oid, {"wikidata": oid, "type": genre,
                                     "roles": set(), "titres": [], "annee": None})
        if genre == "série":  # une œuvre classée à la fois film et série : on la traite en série
            o["type"] = "série"
        o["roles"].add(v("role"))
        for t in [v("fr"), v("orig"), v("en")] + (v("alts") or "").split("|"):
            if t and t not in o["titres"]:
                o["titres"].append(t)
        if v("annee"):
            a = int(float(v("annee")))
            o["annee"] = a if o["annee"] is None else min(o["annee"], a)  # première sortie
    resultat = []
    for o in oeuvres.values():
        if not o["titres"]:
            continue
        o["roles"] = sorted(o["roles"])
        resultat.append(o)
    resultat.sort(key=lambda o: (o["annee"] or 9999, o["titres"][0]))
    return resultat


def main():
    ap = argparse.ArgumentParser(description="Filmographies Wikidata pour Radar Scénario")
    ap.add_argument("--watchlist", default="watchlist.json")
    ap.add_argument("--output", default="oeuvres.json")
    args = ap.parse_args()

    with open(args.watchlist, encoding="utf-8") as f:
        auteurs = json.load(f).get("auteurs", [])

    precedent = {}
    if os.path.exists(args.output):
        with open(args.output, encoding="utf-8") as f:
            precedent = {a["nom"]: a for a in json.load(f).get("auteurs", [])}

    sortie = []
    for a in auteurs:
        nom = a["nom"].strip()
        print(f"✍️  {nom}", file=sys.stderr)
        try:
            qid = a.get("wikidata") or chercher_qid(nom)
            oeuvres = filmographie(qid) if qid else []
        except RuntimeError as e:
            print(f"   ⚠️  Wikidata indisponible : {e}", file=sys.stderr)
            qid, oeuvres = a.get("wikidata"), []
        if not oeuvres and nom in precedent:
            print("   ↩︎  rien reçu : on garde la version précédente", file=sys.stderr)
            sortie.append(precedent[nom])
            continue
        print(f"   {len(oeuvres)} œuvres", file=sys.stderr)
        sortie.append({"nom": nom, "wikidata": qid, "oeuvres": oeuvres})
        time.sleep(1)  # politesse envers Wikidata

    if not any(a.get("oeuvres") for a in sortie):
        sys.exit("❌ Aucune œuvre récupérée : oeuvres.json n'est pas modifié.")

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump({"generated_at": datetime.now(timezone.utc).isoformat(),
                   "source": "Wikidata", "auteurs": sortie}, f, ensure_ascii=False, indent=2)
    print(f"💾 {sum(len(a['oeuvres']) for a in sortie)} œuvres écrites dans {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
