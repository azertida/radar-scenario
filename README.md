# radar-scenario
Scénarios, scripts, histoires, dialogues

Radar TV des œuvres écrites par les scénaristes, dialoguistes et créateurs de séries que je suis.

Pickx ne donne pas les scénaristes : `oeuvres.py` récupère les filmographies sur Wikidata
(scénario P58, création P170), complétées par les liens des sections d'écriture de l'article
Wikipédia (fr) de l'auteur (dialogues, adaptation…). Le tout va dans `oeuvres.json`, puis
`radar.py` cherche ces titres dans la grille, avec l'année pour confirmer.

Ajouter un auteur : une ligne dans `watchlist.json`. L'identifiant Wikidata est facultatif mais
conseillé. Options : `"wikipedia": "Titre exact de l'article"` si le bon article n'est pas trouvé,
`"wikipedia": false` pour ne pas lire Wikipédia pour cet auteur.
