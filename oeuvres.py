#!/usr/bin/env python3
"""
Radar Scénario — filmographies depuis Wikidata
==============================================
Pour chaque auteur de watchlist.json, récupère sur Wikidata les œuvres
(films, téléfilms, séries) dont il ou elle est :
  - scénariste (P58)        → rôle « scénario »
  - créateur/créatrice (P170) → rôle « création » (séries surtout)

Passe par l'API classique de Wikidata (recherche haswbstatement puis
wbgetentities), pas par le service SPARQL : celui-ci répond souvent
« 429 Too Many Requests » ou expire depuis les machines de GitHub.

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
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://www.wikidata.org/w/api.php"
WIKIPEDIA = "https://fr.wikipedia.org/w/api.php"
HEADERS = {
    "User-Agent": "radar-scenario/1.0 (https://github.com/azertida/radar-scenario)",
    "Accept": "application/json",
}

# Types d'œuvres retenus : ces types et tous leurs sous-types
# (sitcom, série comique, film noir, téléfilm…). Les épisodes n'en font pas partie.
TYPES = {
    "Q11424": "film",
    "Q5398426": "série",
}
PROPRIETES = {"P58": "scénario", "P170": "création"}
PROFONDEUR_MAX = 8  # étages de « sous-classe de » explorés pour classer un type

MOTS_METIER = ("scénar", "dialog", "screenwriter", "writer", "réalisat", "cinéaste",
               "film director", "filmmaker")


def api(params, tentatives=4, base=None):
    """Appel à l'API Wikidata (ou Wikipédia), en respectant le délai demandé en cas de 429."""
    params = dict(params, format="json")
    url = f"{base or API}?{urllib.parse.urlencode(params)}"
    erreur = None
    for essai in range(1, tentatives + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read().decode("utf-8"))
            if "error" in data:
                raise RuntimeError(data["error"].get("info", data["error"]))
            return data
        except urllib.error.HTTPError as e:
            erreur = e
            attente = int(e.headers.get("Retry-After") or 0) or 10 * essai
        except Exception as e:
            erreur = e
            attente = 10 * essai
        print(f"   ⚠️  essai {essai}/{tentatives} : {erreur} — nouvel essai dans {attente} s", file=sys.stderr)
        time.sleep(min(attente, 120))
    raise RuntimeError(erreur)


def chercher_qid(nom):
    """Trouve l'identifiant Wikidata d'un auteur à partir de son nom."""
    data = api({"action": "wbsearchentities", "search": nom, "language": "fr",
                "uselang": "fr", "type": "item", "limit": 7})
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


def items_avec(propriete, qid):
    """Identifiants des fiches qui ont « propriete = qid » (ex. P58 = Billy Wilder)."""
    ids, offset = [], 0
    while True:
        data = api({"action": "query", "list": "search", "srnamespace": "0",
                    "srsearch": f"haswbstatement:{propriete}={qid}",
                    "srlimit": "500", "sroffset": str(offset), "srprop": ""})
        ids += [r["title"] for r in data["query"]["search"]]
        suite = data.get("continue", {}).get("sroffset")
        if not suite:
            return ids
        offset = suite


def fiches(ids, props="labels|aliases|claims"):
    """Fiches Wikidata complètes, par paquets de 50."""
    res = {}
    ids = list(ids)
    for i in range(0, len(ids), 50):
        data = api({"action": "wbgetentities", "ids": "|".join(ids[i:i + 50]),
                    "props": props, "languages": "fr|en"})
        res.update(data.get("entities") or {})
        time.sleep(0.5)
    return res


def valeurs(fiche, propriete):
    """Valeurs d'une propriété : identifiants (Q…), textes ou dates."""
    out = []
    for c in (fiche.get("claims") or {}).get(propriete, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, dict):
            v = v.get("id") or v.get("text") or v.get("time")
        if v:
            out.append(v)
    return out


_genres = {}  # cache : type → 'film' | 'série' | None


def classer_types(types):
    """Remonte « sous-classe de » (P279) pour savoir quels types sont des films ou des séries."""
    a_faire = [t for t in types if t not in _genres]
    if not a_faire:
        return
    parents = {}               # type → ses classes parentes
    frontiere = set(a_faire)
    for _ in range(PROFONDEUR_MAX):
        frontiere -= set(parents) | set(TYPES)
        if not frontiere:
            break
        for tid, f in fiches(frontiere, props="claims").items():
            parents[tid] = valeurs(f, "P279")
        frontiere = {p for ps in parents.values() for p in ps}

    def genre(t, vus=()):
        if t in TYPES:
            return TYPES[t]
        if t in vus:
            return None
        trouves = {genre(p, vus + (t,)) for p in parents.get(t, [])}
        return "série" if "série" in trouves else ("film" if "film" in trouves else None)

    for t in a_faire:
        _genres[t] = genre(t)


def filmographie(qid):
    """Œuvres d'un auteur : liste de dicts {wikidata, type, roles, titres, annee}."""
    roles = {}
    for prop, role in PROPRIETES.items():
        for oid in items_avec(prop, qid):
            roles.setdefault(oid, set()).add(role)
    return construire(roles)


def construire(roles):
    """{QID: rôles} → œuvres (films et séries seulement), avec titres, année, type."""
    if not roles:
        return []
    entites = fiches(roles)
    classer_types({t for f in entites.values() for t in valeurs(f, "P31")})

    resultat = []
    for oid, f in entites.items():
        genres = {_genres.get(t) for t in valeurs(f, "P31")}
        genre = "série" if "série" in genres else ("film" if "film" in genres else None)
        if not genre:  # épisodes, pièces, livres… : écartés
            continue
        titres = []
        lab, ali = f.get("labels") or {}, f.get("aliases") or {}
        candidats = ([lab.get("fr", {}).get("value")] + valeurs(f, "P1476") + [lab.get("en", {}).get("value")]
                     + [a["value"] for lg in ("fr", "en") for a in ali.get(lg, [])])
        for t in candidats:
            if t and t not in titres:
                titres.append(t)
        if not titres:
            continue
        annees = [int(d[1:5]) for d in valeurs(f, "P577") if d[1:5].isdigit()]
        resultat.append({"wikidata": oid, "type": genre, "roles": sorted(roles[oid]),
                         "titres": titres, "annee": min(annees) if annees else None})
    resultat.sort(key=lambda o: (o["annee"] or 9999, o["titres"][0]))
    return resultat


# ============================================================
# COMPLÉMENT WIKIPÉDIA
# ============================================================
# Wikidata n'a pas de crédit « dialogues » et oublie des œuvres. L'article
# Wikipédia (fr) de l'auteur a souvent une filmographie détaillée : on y
# prend les LIENS des sections d'écriture, puis chaque film lié passe par
# sa fiche Wikidata (titres, année, type). On ne lit pas le texte libre.

ECRITURE = ("scénar", "dialog", "adapt", "auteur", "écri", "scripte")
EXCLUS = ("acteur", "actrice", "interpr", "réalisat", "producti", "musique",
          "théâtre", "roman", "livre", "ouvrage", "bibliograph", "discograph",
          "distinction", "récompense", "hommage", "voir aussi", "notes", "référence")


def article_wikipedia(qid, impose=None):
    """Titre de l'article Wikipédia (fr) de l'auteur."""
    if impose:
        return impose
    data = api({"action": "wbgetentities", "ids": qid, "props": "sitelinks", "sitefilter": "frwiki"})
    lien = ((data.get("entities") or {}).get(qid, {}).get("sitelinks") or {}).get("frwiki")
    return lien["title"] if lien else None


def sections_ecriture(article):
    """Numéros des sections à lire, et ceux à retrancher (acteur, réalisateur…)."""
    data = api({"action": "parse", "page": article, "prop": "sections", "redirects": "1"}, base=WIKIPEDIA)
    sections = data.get("parse", {}).get("sections") or []
    nom = lambda sec: sec.get("line", "").lower()
    # « Réalisateur et scénariste » compte : il a écrit ces films
    ecriture = [sec for sec in sections if any(m in nom(sec) for m in ECRITURE)]
    if ecriture:
        return [sec["index"] for sec in ecriture], []
    # Pas de section d'écriture : on prend « Filmographie » sans ses sous-sections exclues
    filmo = [sec for sec in sections if "filmo" in nom(sec)]
    if not filmo:
        return [], []
    racine = filmo[0]
    sous = [sec for sec in sections if sec.get("number", "").startswith(racine.get("number", "") + ".")]
    return [racine["index"]], [sec["index"] for sec in sous if any(m in nom(sec) for m in EXCLUS)]


def liens_section(article, index):
    data = api({"action": "parse", "page": article, "prop": "links", "section": index,
                "redirects": "1"}, base=WIKIPEDIA)
    return {l["*"] for l in data.get("parse", {}).get("links") or [] if l.get("ns") == 0 and "exists" in l}


def qids_des_pages(titres):
    """Titres d'articles Wikipédia → identifiants Wikidata."""
    qids, titres = set(), sorted(titres)
    for i in range(0, len(titres), 50):
        data = api({"action": "query", "prop": "pageprops", "ppprop": "wikibase_item",
                    "redirects": "1", "titles": "|".join(titres[i:i + 50])}, base=WIKIPEDIA)
        for page in (data.get("query", {}).get("pages") or {}).values():
            q = page.get("pageprops", {}).get("wikibase_item")
            if q:
                qids.add(q)
        time.sleep(0.5)
    return qids


def complement_wikipedia(qid, impose=None):
    """{QID d'œuvre: {'écriture (Wikipédia)'}} trouvés dans l'article de l'auteur."""
    article = article_wikipedia(qid, impose)
    if not article:
        print("   (pas d'article Wikipédia en français)", file=sys.stderr)
        return {}
    a_lire, a_retirer = sections_ecriture(article)
    if not a_lire:
        print(f"   (Wikipédia « {article} » : aucune section de filmographie reconnue)", file=sys.stderr)
        return {}
    liens = set()
    for i in a_lire:
        liens |= liens_section(article, i)
    for i in a_retirer:
        liens -= liens_section(article, i)
    print(f"   Wikipédia « {article} » : {len(liens)} liens dans les sections d'écriture", file=sys.stderr)
    return {q: {"écriture (Wikipédia)"} for q in qids_des_pages(liens)}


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
            if qid and a.get("wikipedia") is not False:
                try:
                    connus = {o["wikidata"] for o in oeuvres}
                    extra = {q: r for q, r in complement_wikipedia(qid, a.get("wikipedia")).items()
                             if q not in connus and q != qid}
                    ajouts = construire(extra)
                    print(f"   + {len(ajouts)} œuvres trouvées seulement dans Wikipédia", file=sys.stderr)
                    oeuvres = sorted(oeuvres + ajouts, key=lambda o: (o["annee"] or 9999, o["titres"][0]))
                except RuntimeError as e:
                    print(f"   ⚠️  complément Wikipédia indisponible : {e}", file=sys.stderr)
        except RuntimeError as e:
            print(f"   ⚠️  Wikidata indisponible : {e}", file=sys.stderr)
            qid, oeuvres = a.get("wikidata"), []
        if not oeuvres and nom in precedent:
            print("   ↩︎  rien reçu : on garde la version précédente", file=sys.stderr)
            sortie.append(precedent[nom])
            continue
        print(f"   {len(oeuvres)} œuvres", file=sys.stderr)
        sortie.append({"nom": nom, "wikidata": qid, "oeuvres": oeuvres})
        time.sleep(2)  # politesse envers Wikidata

    if not any(a.get("oeuvres") for a in sortie):
        sys.exit("❌ Aucune œuvre récupérée : oeuvres.json n'est pas modifié.")

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump({"generated_at": datetime.now(timezone.utc).isoformat(),
                   "source": "Wikidata", "auteurs": sortie}, f, ensure_ascii=False, indent=2)
    print(f"💾 {sum(len(a['oeuvres']) for a in sortie)} œuvres écrites dans {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
