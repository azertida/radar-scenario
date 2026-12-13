# radar-scenario
Scénarios, scripts, histoires, dialogues

Radar TV des œuvres écrites par les scénaristes, dialoguistes et créateurs de séries que je suis.

Pickx ne donne pas les scénaristes : `oeuvres.py` récupère les filmographies sur Wikidata
(scénario P58, création P170) dans `oeuvres.json`, puis `radar.py` cherche ces titres dans la grille,
avec l'année pour confirmer. Ajouter un auteur : une ligne dans `watchlist.json`
(l'identifiant Wikidata est facultatif mais conseillé).
