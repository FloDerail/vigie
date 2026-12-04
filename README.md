<p align="center">
  <img src="share/icons/vigie.svg" width="128" alt="Vigie">
</p>

# Vigie

**Surveiller, comprendre et prévenir les blocages d'un poste Linux.**
Logiciel libre par **[Florian Dérail](https://florianderail.fr)**.
*A watchdog for the Linux desktop: it warns you before the freeze, and tells you what happened after one.*

📖 **Commandes et réglages : [docs/COMMANDES.md](docs/COMMANDES.md)** ·
🇬🇧 **English: [README.en.md](README.en.md)** ·
🔧 **Détails techniques : [docs/TECHNIQUE.md](docs/TECHNIQUE.md)**

> *« Mon ordinateur se figeait après une ou deux heures, souris et clavier morts,
> sans laisser la moindre trace. J'ai écrit Vigie pour qu'il en laisse une. »*

Vigie est une **vigie de quart** pour votre ordinateur : il regarde la mémoire, le
swap, le processeur, la carte graphique, les écrans et vos applications les plus
lourdes, et il vous prévient **avant** que la machine ne se bloque. Quand un gel
arrive malgré tout, il a déjà noté ce qui se passait dans les minutes d'avant.

Une fenêtre claire, un score de santé, des phrases en français, et aucune
connaissance technique nécessaire. Tout se passe sur votre machine.

## Ce que ça change au quotidien

- **Vous êtes prévenu à temps.** « La mémoire disponible passe sous 10 % — Opera
  en consomme 6,1 Gio, Drift 2,3 Gio. » Une alerte nomme le problème, la ressource
  et le coupable, avant la saturation.
- **Vous savez quoi faire.** Chaque alerte propose une action concrète et sans
  risque, et vous pouvez arrêter une application bloquée d'un clic, avec
  confirmation.
- **Vous comprenez enfin vos blocages.** Après un gel complet, la boîte noire
  raconte la fin : à quelle heure la machine a cessé de répondre, et dans quel
  état (swap saturé, pression mémoire, disque à la peine).
- **Votre travail reste intact.** Vigie ne ferme jamais un logiciel de montage
  vidéo, ne supprime aucun fichier, ne touche ni au noyau ni au pilote graphique.

## Fonctionnalités

**Le tableau de bord**

- Un **anneau de santé** et un score sur 100 (« Bon », « À surveiller »,
  « Dégradé », « Critique »), avec la raison en une phrase.
- Mémoire et swap, processeur, GPU Intel, état des **trois écrans**, espace disque,
  températures quand les capteurs les exposent.
- Les **applications les plus gourmandes**, classées par mémoire réellement
  utilisée, pas par simple somme de processus.
- Les **alertes récentes**, l'**historique des incidents** et les **actions
  recommandées**, dans la même fenêtre.
- Des **graphiques simples** pour voir une dérive sur les dernières minutes.

**Avant le blocage**

- Seuils d'alerte pour la mémoire, le swap et le processeur, réglables sans
  éditer un fichier : **⋮ → Préférences** (`Ctrl + ,`).
- Détection d'une **fuite mémoire** : une consommation qui monte régulièrement
  sans redescendre, sur plusieurs minutes, pas un pic isolé.
- Détection des **processus bloqués** (ceux qui n'avancent plus du tout).
- **Alerte « risque de gel »** : plusieurs signaux faibles réunis (swap saturé,
  pression mémoire, disque lent, mémoire quasi vide) valent un avertissement
  clair — un seul signal isolé reste silencieux.

**Après un gel complet**

- Une **boîte noire** sur disque : un relevé court et régulier (mémoire, swap,
  pression, charge, trois plus gros logiciels). Elle survit au blocage parce
  qu'elle écrit sans attendre.
- `vigie blackbox --report` reconstruit la chronologie, repère le trou (le
  moment où les mesures s'arrêtent) et compare les minutes d'avant et d'après.
- Des **rapports exportables** en HTML ou JSON, lisibles par vous ou par un
  assistant IA si vous le souhaitez.

**Protection à trois niveaux**

- **Alerte** : notification native, journalisée, avec le coupable nommé.
- **Correction douce** : uniquement ce qui est sans danger — ses propres fichiers
  temporaires, sa propre mémoire, la collecte d'informations.
- **Récupération** : arrêt d'une application figée **sur votre confirmation**,
  jamais automatiquement pour un logiciel de montage vidéo.

## Ce que Vigie ne fera jamais, même si vous le demandez

- supprimer un fichier personnel, un projet ou un montage vidéo ;
- fermer ou relancer **Drift** : il est signalé, jamais touché ;
- tuer une application pour la seule raison qu'elle utilise de la mémoire ;
- vider le cache mémoire « pour faire de la place » : cela ne libère rien d'utile ;
- redémarrer l'ordinateur, GNOME, Wayland, le pilote graphique ou le noyau ;
- envoyer quoi que ce soit sur Internet.

Chaque action est **journalisée**, tout est **réversible**, et un mode
**simulation** (DRY RUN) montre ce que Vigie ferait sans rien modifier. Un bouton
coupe immédiatement les corrections automatiques.

## Installation

Prérequis (déjà présents sur Zorin OS 18 / Ubuntu 24.04) : Python 3.11+,
GTK 4 + libadwaita, PyGObject, `psutil`, systemd utilisateur.

```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 python3-psutil
```

Récupérer, essayer, installer :

```bash
git clone https://github.com/FloDerail/vigie.git && cd vigie
./bin/vigie dashboard      # lancer sans rien installer
./install.sh --dry-run     # voir ce qui serait modifié
./install.sh               # installer : service, menu, commande `vigie`
```

L'installation se fait **entièrement dans votre dossier personnel**, sans mot de
passe administrateur. Vigie démarre avec votre session (service `systemd --user`)
et se désinstalle par `./uninstall.sh`.

Deux gestes facultatifs, eux seuls demandent `sudo`, et seulement si vous les
demandez explicitement : activer le **swap compressé** (zram, `scripts/setup-zram.sh`)
ou vider le swap une fois.

## Utilisation

```bash
vigie dashboard                    # le tableau de bord
vigie status                       # état actuel du système et du service
vigie check                        # audit de compatibilité, en clair
vigie settings                     # les réglages (aussi dans Préférences)
vigie blackbox --report            # ce qui s'est passé avant un blocage
vigie report --format html --open  # rapport de diagnostic à partager
```

Toutes les commandes, leurs options et les clés de configuration sont décrites
dans **[docs/COMMANDES.md](docs/COMMANDES.md)**.

## Discrétion

Vigie est fait pour surveiller, pas pour se faire remarquer : quelques
millisecondes de mesure toutes les quelques secondes, une poignée de mégaoctets
de mémoire, une empreinte disque négligeable. La cadence s'accélère uniquement
lorsqu'une ressource approche d'un seuil, et revient au repos ensuite.

## Questions fréquentes

**Est-ce que mes données partent sur Internet ?**
Non. Vigie lit votre machine et écrit son historique chez vous. L'analyse par un
assistant IA est facultative et utilise celui que **vous** avez déjà installé.

**Pourquoi mon écran s'est-il figé alors que Vigie tournait ?**
Quand la machine se bloque complètement, plus aucun programme ne répond, Vigie
compris. C'est exactement pour cela que la boîte noire écrit sur le disque sans
attendre : après le redémarrage, elle raconte les minutes d'avant.

**Est-ce que ça marche avec mes trois écrans et Wayland ?**
Oui : c'est la configuration sur laquelle Vigie est développé et testé au
quotidien (Zorin OS, GNOME, Wayland, deux écrans externes et l'écran intégré).

**Et la dictée vocale ?**
Elle vit dans une application séparée, **[Plume](https://github.com/FloDerail/plume)** :
la parole devient du texte dans n'importe quelle fenêtre. Les deux s'installent
et fonctionnent indépendamment.

## Contribuer

Les rapports de blocage sont la contribution la plus utile : lancez
`vigie blackbox --report` après un gel et joignez le résultat à une
[issue](https://github.com/FloDerail/vigie/issues). Aucune donnée personnelle,
aucun contenu de document, aucune adresse web complète n'y figure.

## Auteur

Vigie est créé et maintenu par **Florian Dérail** — 🌐
[florianderail.fr](https://florianderail.fr) · GitHub
[@FloDerail](https://github.com/FloDerail).

## Licence

Logiciel libre : © 2026 Florian Dérail, sous licence **GPL-3.0-or-later**.
Voir [LICENSE](LICENSE).
