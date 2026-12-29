"""A proved combo in plain words, from its account (`combo_account`): how to start, what to repeat, what each
card does, what a lap leaves and how it ends the game. English and French, each with its own grammar.

A sentence only says what the account holds. A fact with no sentence raises `Unsayable`, and `text` then gives
back what it could not say instead of the steps: a missing explanation, never a wrong one.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

Fact = Mapping[str, Any]


class Unsayable(Exception):
    """A fact these grammars have no sentence for."""


class NP(str):
    """A noun phrase; `de` and `a` are its French contractions."""

    @property
    def de(self) -> str:
        for article, short in (("le ", "du "), ("les ", "des ")):
            if self.startswith(article):
                return short + self[len(article):]
        return ("d'" if self[:1].lower() in "aeiouéèêy" and self[:2].lower() != "yo" else "de ") + self

    @property
    def a(self) -> str:
        for article, short in (("le ", "au "), ("les ", "aux ")):
            if self.startswith(article):
                return short + self[len(article):]
        return "à " + self


COLOURS = {"W": ("white", "blanc"), "U": ("blue", "bleu"), "B": ("black", "noir"), "R": ("red", "rouge"), "G": ("green", "vert"),
           "C": ("colorless", "incolore")}
TOKENS = {"Treasure": "Trésor", "Food": "Nourriture", "Zombie": "Zombie", "Beast": "Bête", "Goblin": "Gobelin", "Squirrel": "Écureuil",
          "Thopter": "Mécanoptère", "Elemental": "Élémental", "Elf Warrior": "Guerrier Elfe", "Eldrazi Spawn": "Engeance Eldrazi",
          "Phyrexian Wurm": "Guivre Phyrexiane", "Drake": "Drakôn", "Spirit": "Esprit", "Human": "Humain", "Soldier": "Soldat"}
NUMBERS = (("no", "aucun"), ("one", "un"), ("two", "deux"), ("three", "trois"), ("four", "quatre"), ("five", "cinq"), ("six", "six"),
           ("seven", "sept"), ("eight", "huit"), ("nine", "neuf"), ("ten", "dix"))
KEYWORDS = {"haste": "la célérité", "lifelink": "le lien de vie", "flying": "le vol", "trample": "le piétinement"}
TYPES = {"Artifact": ("artifacts", "artefacts"), "Creature": ("creatures", "créatures"), "Land": ("lands", "terrains")}

W: dict[str, tuple[str, str]] = {
    # what you do
    "cast free once": ("use {by} to cast {x} for free", "utilisez {by} pour lancer {x} gratuitement"),
    "cast free": ("cast {x} for free with {by}", "lancez {x} gratuitement grâce à {by}"),
    "cast nothing": ("cast {x} for 0", "lancez {x} pour 0"),
    "cast": ("pay {n} to cast {x}", "payez {n} pour lancer {x}"),
    "from graveyard": (" from your graveyard", " depuis votre cimetière"),
    "from library": (" from the top of your library", " depuis le dessus de votre bibliothèque"),
    "choose": ("choose {x}", "choisissez {x}"),
    "no target": ("choose no target", "ne choisissez aucune cible"),
    "hold": ("Do not let it resolve yet", "Ne le laissez pas encore se résoudre"),
    "pay": ("pay {n}", "payez {n}"), "tap": ("tap {x}", "engagez {x}"), "untap": ("untap {x}", "dégagez {x}"),
    "sacrifice": ("sacrifice {x}", "sacrifiez {x}"), "discard": ("discard {x}", "défaussez {x}"), "exile": ("exile {x}", "exilez {x}"),
    "return": ("return {x} to your hand", "renvoyez {x} dans votre main"),
    "pay life": ("pay {n} life", "payez {n} point{s} de vie"),
    "remove counter": ("remove {n} {c} counter{s} from {x}", "retirez {n} marqueur{s} {c} {x.de}"),
    "put counter": ("put {n} {c} counter{s} on {x}", "mettez {n} marqueur{s} {c} sur {x}"),
    "loyalty": ("use the {n} ability of {x}", "utilisez la capacité {n} {x.de}"),
    "to use": (" to use {x}", " pour utiliser {x}"), "use for 0": ("use {x} for 0", "utilisez {x} pour 0"),
    "granted": (" with the ability {by} gives it", " avec la capacité que lui donne {by}"),
    "copy cast": (" to cast a copy of {x}", " pour lancer une copie {x.de}"),
    "for mana": (" for {n}", " pour {n}"), "used for mana": (": you get {n}", " : vous obtenez {n}"),
    "your turn": ("on your turn, {x}", "pendant votre tour, {x}"),
    "enter opening": ("{x} comes into play", "{x} arrive en jeu"),
    "draw opening": ("Draw a card in any way", "Piochez une carte, par n'importe quel moyen"),
    "gain opening": ("Gain 1 life in any way", "Gagnez 1 point de vie, par n'importe quel moyen"),
    "lose opening": ("Make your opponent lose 1 life in any way", "Faites perdre 1 point de vie à votre adversaire, par n'importe quel moyen"),
    # what happens: with a subject | without
    "get": ("you get {x}", "vous obtenez {x}"),
    "to hand": ("{s} returns {x} to your hand", "{s} renvoie {x} dans votre main"),
    "to hand self": ("{x} {comes} back to your hand", "{x} {revient} dans votre main"),
    "to play": ("{s} puts {x} back into play", "{s} remet {x} en jeu"),
    "to play self": ("{x} {comes} back into play", "{x} {revient} en jeu"),
    "to graveyard": ("{s} sends {x} to the graveyard", "{s} envoie {x} au cimetière"),
    "to graveyard self": ("{x} {goes} to the graveyard", "{x} {va} au cimetière"),
    "to exile": ("{s} exiles {x}", "{s} exile {x}"),
    "to exile self": ("{x} {is} exiled", "{x} {va} en exil"),
    "to library self": ("{x} {goes} on top of your library", "{x} {va} sur le dessus de votre bibliothèque"),
    "blink": ("{s} makes {x} leave play and come straight back", "{s} fait sortir {x} du jeu, puis revenir aussitôt"),
    "blink self": ("{x} {leave} play and {come} straight back", "{x} {quitte} le jeu et {revient} aussitôt"),
    "with counters": (" with {n} {c} counter{s}", " avec {n} marqueur{s} {c}"),
    "tapped": (" tapped", " en position engagée"),
    "untaps": ("{s} untaps {x}", "{s} dégage {x}"), "untaps self": ("{x} {untap}", "{x} se {dégage}"),
    "taps": ("{s} taps {x}", "{s} engage {x}"), "taps self": ("{x} {becomes} tapped", "{x} s'{engage}"),
    "draw": ("you draw {n}", "vous piochez {n}"),
    "mill": ("your opponent puts the top {n} of their library into their graveyard",
             "votre adversaire met {n} du dessus de sa bibliothèque dans son cimetière"),
    "selfmill": ("you put the top {n} of your library into your graveyard", "vous mettez {n} du dessus de votre bibliothèque dans votre cimetière"),
    "damage": ("{s} deals {n} damage to {x}", "{s} inflige {n} {point} {x.a}"),
    "hurts itself": ("{s} deals {n} damage to itself", "{s} s'inflige {n} {point}"),
    "lose": ("your opponent loses {n} life", "votre adversaire perd {n} {point}"), "gain life": ("you gain {n} life", "vous gagnez {n} {point}"),
    "lose life": ("you lose {n} life", "vous perdez {n} {point}"),
    "mana": ("you get {n}", "vous obtenez {n}"), "mana each": ("you get {n} for each of your creatures", "vous obtenez {n} pour chacune de vos créatures"),
    "mana by creature": ("you get {n}, one for each of your creatures", "vous obtenez {n}, un pour chacune de vos créatures"), "lands": ("you untap {k} lands, for {n}", "vous dégagez {k} terrains, pour {n}"),
    "lands back": ("your lands come back untapped, for 1 mana each", "vos terrains reviennent dégagés, pour 1 mana chacun"),
    "discards": ("you discard {n}", "vous vous défaussez de {n}"), "discard hand": ("discard your hand", "défaussez-vous de votre main"),
    "prevented": ("{by} stops the {c} counter it asks for", "{by} empêche le marqueur {c} demandé"),
    "ends sacrifice": ("The copies are sacrificed at the end of the turn", "Les copies sont sacrifiées à la fin du tour"),
    "ends sacrifice planeswalker": ("At the end of the turn, the copies are sacrificed unless you control a planeswalker",
                                    "À la fin du tour, les copies sont sacrifiées, sauf si vous contrôlez un planeswalker"),
    "ends exile": ("The copies are exiled at the end of the turn", "Les copies sont exilées à la fin du tour"),
    "lands needed": ("You need {n} land{s} in play. We count one mana for each", "Il faut {n} terrain{s} en jeu. Nous comptons un mana pour chacun"),
    "tap sacrifice": ("tap and sacrifice {x}", "engagez et sacrifiez {x}"),
    "both": ("both leave play and come straight back", "les deux quittent le jeu et reviennent aussitôt"),
    "twice": ("Do this {n} times", "Faites-le {n} fois"),
    "it": ("it", "il"),
    "counters": ("{s} puts {n} {c} counter{pl} on {x}", "{s} met {n} marqueur{pl} {c} sur {x}"),
    "counters off": ("{x} {loses} {n} {c} counter{pl}", "{x} {perd} {n} marqueur{pl} {c}"),
    "cancel": ("{s} cancels {n} {c} counter{pl} on {x}", "{s} annule {n} marqueur{pl} {c} {x.de}"),
    "boost": ("{x} {gets} {k} until end of turn", "{x} {gagne} {k} jusqu'à la fin du tour"),
    "many hands": ("{n} new copies of {s} return {x} to your hand", "{n} nouvelles copies {s.de} renvoient {x} dans votre main"),
    "attach": ("{x} attaches itself to {y}", "{x} s'attache à {y}"),
    "keyword": ("{x} {gains} {k}", "{x} {gagne} {k}"), "colour": ("{x} becomes {k}", "{x} devient {k}"),
    "copyspell": ("{s} copies {x}", "{s} copie {x}"), "copyspell own": ("{s} copies itself", "{s} se copie"), "copyspell choose": (". Choose {y} for the copy", ". Choisissez {y} pour la copie"),
    "turn": ("you take an extra turn", "vous jouez un tour supplémentaire"),
    "venture": ("you move one room further in a dungeon", "vous avancez d'une salle dans un donjon"),
    "dies": ("{x} dies", "{x} meurt"),
    "legend": ("You may keep only one {x}: keep the new one", "Vous ne pouvez garder qu'un exemplaire {x.de} : gardez le nouveau"),
    "fresh free": ("Its free spell is still available", "Son sort gratuit est encore disponible"),
    "fresh": ("It has not been used yet", "Il n'a pas encore servi"),
    "renewed free": ("{x} counts as new, so its free spell is available again", "{x} compte comme nouveau : son sort gratuit est de nouveau disponible"),
    "renewed": ("{x} counts as new, so it can be used again", "{x} compte comme nouveau et peut servir encore"),
    "resolves": ("{x} resolves", "{x} se résout"),
    "arriving": ("as it comes into play, {x}", "en arrivant en jeu, {x}"), "leaving": ("as it leaves play, {x}", "en quittant le jeu, {x}"),
    "payment": ("pay {n}", "payez {n}"),
    "again": ("Go back to step 1", "Recommencez à l'étape 1"),
    # what is needed
    "in play": ("{x} in play", "{x} en jeu"), "in hand": ("{x} in hand", "{x} en main"), "in graveyard": ("{x} in your graveyard", "{x} au cimetière"),
    "on library": ("{x} on top of your library", "{x} sur le dessus de votre bibliothèque"),
    "under": ("{x} under {y}", "{x} sous {y}"), "attached": ("{x} attached to {y}", "{x} attaché {y.a}"),
    "awake": ("{x} must have been in play since your turn began", "{x} {must} être en jeu depuis le début de votre tour"),
    "none": ("None once the pieces are ready", "Aucun une fois les pièces prêtes"),
    "mana to start": ("{n} to start", "{n} pour commencer"),
    "costs": ("{x} costs {n}", "{x} coûte {n}"),
    # jobs
    "job free": ("Casts one {k} from your hand for free on each of your turns", "Lance {k} de votre main gratuitement à chacun de vos tours"),
    "job free new": (". Each new copy has its own free spell", ". Chaque nouvelle copie a son propre sort gratuit"),
    "job free again": (". When it comes back into play, it can do it again", ". Quand il revient en jeu, il peut recommencer"),
    "job permission": ("Lets you cast {x} for free", "Permet de lancer {x} gratuitement"),
    "job cast from": ("Lets you cast {x}{z}", "Permet de lancer {x}{z}"),
    "job swap": ("Swaps an artifact in play with one in your graveyard", "Échange un artefact en jeu avec un artefact de votre cimetière"),
    "job swap any": ("Swaps {x} between play and your graveyard", "Échange {x} entre le jeu et votre cimetière"),
    "when enters": (" when it comes into play", " en arrivant en jeu"), "when leaves": (" when it leaves play", " en quittant le jeu"),
    "when both": (" when it comes into play and when it leaves", " en arrivant en jeu et en le quittant"),
    "job grants": ("Gives {x} the ability that is used", "Donne à {x} la capacité utilisée"),
    "job grants any": ("Gives the ability that is used", "Donne la capacité utilisée"),
    "job counted": ("Only there so that you control {n} {k}", "Sert seulement à avoir {n} {k} en jeu"),
    "job counted by": ("Adds to what {x} counts", "Compte pour {x}"),
    "job choose": ("Targets {x} {n}", "Cible {x} {n}"),
    "job copy": ("Casts a copy of {x} {n}", "Lance une copie {x.de} {n}"),
    "job outlet": ("Lets you sacrifice {x} {n}", "Permet de sacrifier {x} {n}"),
    "job given": ("Is sacrificed", "Est sacrifié"), "job given again": ("Is sacrificed, then cast again", "Est sacrifié, puis lancé de nouveau"),
    "job recast": ("Is cast again and again", "Est lancé encore et encore"),
    "job tapped": ("Is tapped to use the ability {by} gives it", "S'engage pour utiliser la capacité que lui donne {by}"),
    "job no counter": ("Stops the {c} counter that would end the loop", "Empêche le marqueur {c} qui arrêterait la boucle"),
    "job cheaper": ("Makes your spells cost less", "Réduit le coût de vos sorts"),
    # chain
    "ch free": ("a free spell", "un sort gratuit"), "ch mana each": ("mana for each creature", "du mana pour chaque créature"), "ch copyall": ("a copy of each creature", "une copie de chaque créature"),
    "ch copy": ("a copy of {x}", "une copie {x.de}"), "ch tokens": ("{x}", "{x}"), "ch hand": ("{x} back in hand", "{x} de retour en main"),
    "ch play": ("{x} back in play", "{x} de retour en jeu"), "ch untap": ("{x} untapped", "{x} de nouveau disponible{s}"),
    "ch grave": ("{x} in the graveyard", "{x} au cimetière"), "ch blink": ("{x} out and back", "sortie et retour {x.de}"),
    "ch damage": ("{n} damage", "{n} {point}"), "ch lose": ("{n} life lost", "{n} {point} en moins"), "ch life": ("{n} life", "{n} {point}"),
    "ch cards": ("{n}", "{n}"), "ch mill": ("{n} milled", "{n} au cimetière"), "ch room": ("a room", "une salle"), "ch turn": ("a turn", "un tour"),
    "ch counter": ("a {c} counter", "un marqueur {c}"), "ch copyspell": ("a copy of {x}", "une copie {x.de}"),
    # gains
    "g tokens": ("{at}{n} new {h}creature{s}", "{at}{n} nouvelle{s} créature{s}{h}"), "g casts": ("{n} more spell{s} cast", "{n} sort{s} de plus lancé{s}"),
    "g damage": ("{n} damage to your opponent", "{n} {point} à votre adversaire"), "g lose": ("{n} life lost by your opponent", "{n} {point} en moins pour votre adversaire"),
    "g life": ("{n} life", "{n} {point}"), "g draws": ("{n} drawn", "{n} piochée{s}"), "g mana": ("{at}{n}", "{at}{n}"), "g mill": ("{n} into their graveyard", "{n} dans son cimetière"),
    "g selfMill": ("{n} into your graveyard", "{n} dans votre cimetière"), "g ventures": ("{n} dungeon room{s}", "{n} salle{s} de donjon"),
    "g turns": ("{n} extra turn{s}", "{n} tour{s} supplémentaire{s}"), "g counters": ("{n} counter{s}", "{n} marqueur{s}"),
    "g power": ("{n} power", "{n} en force"), "g artifacts": ("{n} token{s}", "{n} jeton{s}"),
    # after
    "waiting": ("{x} is still waiting while you loop. It resolves when you stop", "{x} attend pendant toute la boucle. Il se résout quand vous arrêtez"),
    "swells": ("Each loop copies all your creatures, so it makes more than the last", "Chaque boucle copie toutes vos créatures : elle en fait donc plus que la précédente"),
    "growth": ("The first loop gives {a} creatures and the next one {b}: each loop makes more than the last",
               "La première boucle donne {a} créatures, la suivante {b} : chaque boucle en fait plus que la précédente"),
    "rooms": ("We have not worked out what the dungeon rooms do", "Nous n'avons pas encore calculé l'effet des salles du donjon"),
    "rooms all": ("Go through {x} by these rooms: {y}. Then start it again", "Traversez {x} par ces salles : {y}. Puis recommencez-le"),
    "room of": ("in {x}, {does}", "dans {x}, {does}"), "room last": ("the last room, {x}, {does}", "la dernière salle, {x}, {does}"),
    "f rooms": ("Repeat until your opponent has no life left. Each trip through the dungeon takes {n} life",
                "Répétez jusqu'à ce que votre adversaire n'ait plus de points de vie. Chaque passage dans le donjon lui en retire {n}"),
    "f rooms draw": (" and draws you {n}, so watch your library", " et vous fait piocher {n} : surveillez votre bibliothèque"),
    "no dungeon": ("Do not finish {x}: the loop would stop", "Ne terminez pas {x} : la boucle s'arrêterait"),
    "no win": ("This loop does not win by itself", "Cette boucle ne gagne pas la partie à elle seule"),
    "library": ("Stop before your library is empty", "Arrêtez avant de vider votre bibliothèque"),
    # finish
    "f damage": ("Nothing more is needed. Repeat until your opponent has no life left", "Rien de plus. Répétez jusqu'à ce que votre adversaire n'ait plus de points de vie"),
    "f mill": ("Repeat until their library is empty. They lose when they have to draw", "Répétez jusqu'à vider sa bibliothèque. Votre adversaire perd en devant piocher"),
    "f haste": ("Attack. The new creatures have haste, so they can attack right away", "Attaquez. Les nouvelles créatures ont la célérité et peuvent attaquer tout de suite"),
    "f wait": ("Attack on your next turn. The new creatures cannot attack yet", "Attaquez à votre prochain tour. Les nouvelles créatures ne peuvent pas encore attaquer"),
    "f storm": ("Cast it last, for {n}. Its storm copies it for every spell cast before it this turn",
                "Lancez-le en dernier, pour {n}. Sa déferlante le copie pour chaque sort lancé avant lui ce tour-ci"),
    "f each": ("With it in play, {x}", "Avec cette carte en jeu, {x}"),
    "f each damage": ("each loop takes {n} life from your opponent", "chaque boucle retire {n} {point} à votre adversaire"),
    "f each mill": ("each loop puts the top {n} of their library into their graveyard", "chaque boucle met au cimetière {n} du dessus de la bibliothèque de votre adversaire"),
    "f each turns": ("each loop gives you an extra turn", "chaque boucle vous donne un tour supplémentaire"),
    "f each tokens": ("each loop makes {n} creature{s}", "chaque boucle crée {n} créature{s}"),
    "f each power": ("each loop gives {n} more power to a creature", "chaque boucle donne {n} de force de plus à une créature"),
    "f each counters": ("each loop puts {n} more +1/+1 counter{s} on a creature", "chaque boucle met {n} marqueur{s} +1/+1 de plus sur une créature"),
    "f now all": ("They have haste, so they can attack right away", "Elles ont la célérité et peuvent attaquer tout de suite"),
    "f now some": ("Those with haste can attack right away, the others on your next turn",
                   "Celles qui ont la célérité peuvent attaquer tout de suite, les autres à votre prochain tour"),
    "f now none": ("They can attack on your next turn", "Elles peuvent attaquer à votre prochain tour"),
    "f one all": ("It has haste, so it can attack right away", "Elle a la célérité et peut attaquer tout de suite"),
    "f one none": ("It can attack on your next turn", "Elle peut attaquer à votre prochain tour"),
    "f each cast": ("each loop casts a spell it waits for", "chaque boucle lance un sort que cette carte attend"),
    "f grown": ("It can attack this turn if you have had it since your turn began", "Elle peut attaquer ce tour-ci si vous l'avez depuis le début de votre tour"),
    "for price": ("for {n}", "pour {n}"), "for free": ("for free", "gratuitement"),
    "f colour": (". The loop does not make {k} mana, so keep some ready", ". La boucle ne produit pas de mana {k} : gardez-en"),
}

CAUSED = (
    ("you get ", "gives you "), ("you draw ", "draws you "), ("you gain ", "gains you "), ("you put the ", "puts the "), ("you move ", "moves you "),
    ("you take ", "gives you "), ("your lands untap", "untaps your lands"), ("your opponent loses (.*)", r"makes your opponent lose \1"),
    ("your opponent puts ", "makes your opponent put "), ("you discard ", "makes you discard "), ("you untap ", "untaps "),
    ("your lands come back", "brings your lands back"),
    ("vous obtenez ", "vous donne "), ("vous piochez ", "vous fait piocher "), ("vous gagnez ", "vous fait gagner "), ("vous mettez ", "met "),
    ("vous avancez ", "vous fait avancer "), ("vous jouez ", "vous donne "), ("vous dégagez ", "dégage "),
    ("vos terrains reviennent dégagés", "ramène vos terrains dégagés"), ("vous vous défaussez ", "vous fait défausser "),
    ("votre adversaire perd (.*)", r"fait perdre \1 à votre adversaire"), ("votre adversaire met (.*) de sa bibliothèque dans son cimetière", r"met au cimetière \1 de la bibliothèque de votre adversaire"),
)
"""`You draw a card`, said of the card that does it."""

AGAIN = (
    (r"puts (.+?) back into play and attaches itself to \1(?=\W|$)", r"puts \1 back into play and attaches itself to it"),
    (r"remet (.+?) en jeu et s'attache à \1(?=\W|$)", r"remet \1 en jeu et s'y attache"),
    (r"untaps (.+?) and \1 gains haste", r"untaps \1 and gives it haste"),
    (r"dégage (.+?) et \1 gagne la célérité", r"dégage \1 et lui donne la célérité"),
)
"""The same card named twice in a row."""

RESULTS = {"turns": ("Infinite turns", "Tours infinis"), "damage": ("Infinite damage", "Dégâts infinis"), "mill": ("Mill their whole library", "Vider sa bibliothèque"),
           "tokens": ("Infinite creatures", "Créatures infinies"), "hasty": ("Infinite hasty creatures", "Créatures infinies, avec la célérité"),
           "mana": ("Infinite mana", "Mana infini"), "draws": ("Draw your whole library", "Piocher toute sa bibliothèque"),
           "selfMill": ("Your whole library in your graveyard", "Toute votre bibliothèque au cimetière"), "life": ("Infinite life", "Points de vie infinis"),
           "ventures": ("Endless dungeons", "Donjons sans fin"), "counters": ("Infinite counters", "Marqueurs infinis"),
           "power": ("Infinite power", "Force infinie"), "casts": ("Endless spell casts", "Sorts lancés sans fin")}


def short(name: str, kind: str, others: Sequence[str]) -> str:
    """The name players use for a legendary card: what comes before its title, unless another card starts the same."""
    if "Legendary" not in kind:
        return name
    head = re.split(r", | the | and | of ", name)[0]
    return name if head == name or any(o != name and o.startswith(head) for o in others) else head


class Voice:
    """One language: how things are named, joined and counted, and the sentences of the account."""

    def __init__(self, account: Fact, language: str) -> None:
        self.a, self.l = account, 0 if language == "en" else 1
        self.names = {n: short(n, k, list(account["types"])) for n, k in account["types"].items()}
        steps = [*account["setup"], *account["loop"]]
        self.freely = {(s.get("with") or {}).get("card") for s in steps if s.get("once") and s.get("free")}

    # -- words ----------------------------------------------------------------------------------------------------

    def say(self, key: str, **words: Any) -> str:
        return W[key][self.l].format(**words)

    def sentence(self, text: str) -> str:
        text = text.strip()
        for long, brief in AGAIN:
            text = re.sub(long, brief, text)
        return text[:1].upper() + text[1:] + ("" if text.endswith(".") else ".")

    def join(self, parts: Sequence[str]) -> NP:
        parts = list(parts)
        last = (" and ", " et ")[self.l]
        return NP(parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + last + parts[-1])

    def count(self, n: float, one: tuple[str, str], many: tuple[str, str]) -> str:
        return f"{n:g} {(one if abs(n) < (2 if self.l else 1.5) else many)[self.l]}"

    def word(self, n: float) -> str:
        return NUMBERS[int(n)][self.l] if n == int(n) and 0 <= n <= 10 else f"{n:g}"

    def points(self, n: float, damage: bool = False) -> str:
        """French only: the unit after a number of damage or life."""
        return ("blessure" if damage else "point de vie") if n < 2 else ("blessures" if damage else "points de vie")

    def cards(self, n: float) -> str:
        return ("a card", "une carte")[self.l] if n == 1 else f"{self.word(n)} {('cards', 'cartes')[self.l]}"

    def top(self, n: float) -> str:
        """The `n` cards on top."""
        if self.l:
            return "la carte" if n == 1 else f"les {self.word(n)} cartes"
        return "card" if n == 1 else f"{self.word(n)} cards"

    def mana(self, n: float, of: Mapping[str, float] | None = None) -> str:
        of = {k: v for k, v in (of or {}).items() if v}
        if len(of) > 1 and "r" not in of and "*" not in of:
            return self.join([self.mana(v, {k: v}) for k, v in of.items()])
        kind = next(iter(of), "") if len(of) == 1 else ""
        if kind in COLOURS:
            return f"{n:g} {COLOURS[kind][0]} mana" if not self.l else f"{n:g} mana{'s' if n > 1 else ''} {self.shade(kind, n)}"
        if kind == "*":
            return self.plain(n) + (" of any color", " de la couleur de votre choix")[self.l]
        return self.plain(n)

    def plain(self, n: float) -> str:
        return f"{n:g} mana{'s' if self.l and n > 1 else ''}"

    def shade(self, kind: str, n: float) -> str:
        return COLOURS[kind][self.l] + ("s" if self.l and n > 1 else "")

    def price(self, cost: Fact) -> str:
        """A cost in mana, with the colours it asks for."""
        n, pips = int(cost.get("mana") or cost.get("n") or 0), {k: v for k, v in (cost.get("pips") or {}).items() if k != "C"}
        if not pips:
            return self.plain(n)
        if len(pips) == 1 and sum(pips.values()) == n:
            return self.mana(n, {next(iter(pips)): n})
        return f"{self.plain(n)} ({self.join([f'{v} {self.shade(k, v)}' for k, v in pips.items()])})"

    def token(self, name: str) -> tuple[str, str]:
        """(size, kind) of a token named like `3/3 Golem token`."""
        found = re.fullmatch(r"(?:(\S+/\S+) )?(.+?) token", name)
        if found is None:
            raise Unsayable(name)
        return found[1] or "", TOKENS.get(found[2], found[2]) if self.l else found[2]

    def np(self, ref: Fact, other: bool = False) -> NP:
        kind = ref["is"]
        if kind in {"you", "opponent"}:
            return NP({"you": ("yourself", "vous-même"), "opponent": ("your opponent", "votre adversaire")}[kind][self.l])
        if kind == "extra":
            land = "land" in ref["card"]
            return NP((("the basic land", "le terrain de base") if land else ("the other creature", "l'autre créature"))[self.l])
        if kind == "token":
            size, name = self.token(ref["card"])
            return NP(f"un jeton {name}" if self.l else f"{'an' if name[:1] in 'AEIOU' else 'a'} {name} token")
        if kind != "card":
            raise Unsayable(kind)
        name, which = NP(self.names.get(ref["card"], ref["card"])), ref.get("which")
        if other:
            return NP(f"l'autre {name}" if self.l else f"the other {name}")
        if which in {"new", "a new"}:
            article = (("the", "la") if which == "new" else ("a", "une"))[self.l]
            return NP(f"{article} nouvelle copie {name.de}" if self.l else f"{article} new {name}")
        if which == "other":
            return NP(f"l'autre {name}" if self.l else f"the other {name}")
        if which == "first":
            return NP(f"{'l' + chr(39)}exemplaire d'origine {name.de}" if self.l else f"the original {name}")
        return name

    def nps(self, refs: Sequence[Fact], actor: Fact | None = None) -> NP:
        """Several things; two of the same are counted."""
        out: list[str] = []
        for ref in refs:
            twin = actor is not None and ref.get("card") == actor.get("card") and ref.get("id") != actor.get("id") and ref.get("which") == "one"
            out.append(self.np(ref, twin))
        return self.join(list(dict.fromkeys(out)))

    def verb(self, plural: bool) -> dict[str, str]:
        en = {"comes": "come", "goes": "go", "is": "are", "leave": "leave", "come": "come", "untap": "untap", "becomes": "become", "loses": "lose", "gains": "gain"}
        one = {"comes": "comes", "goes": "goes", "is": "is", "leave": "leaves", "come": "comes", "untap": "untaps", "becomes": "becomes", "loses": "loses", "gains": "gains"}
        fr = {"revient": "reviennent", "va": "vont", "quitte": "quittent", "dégage": "dégagent", "engage": "engagent", "perd": "perdent", "gagne": "gagnent"}
        en["gets"], one["gets"] = "get", "gets"
        return {**(en if plural else one), **(fr if plural else {k: k for k in fr})}

    # -- what you do ----------------------------------------------------------------------------------------------

    def action(self, step: Fact, then: Fact | None = None) -> str:
        return self._cast(step) if step["do"] == "cast" else self._activate(step, then)

    def _cast(self, step: Fact) -> str:
        x, cost = self.np({**step["actor"], "which": None}), step.get("cost") or {}
        by = step.get("with")
        where = self.say("from " + step["from"]) if step["from"] in {"graveyard", "library"} else ""
        if step["from"] not in {"hand", "graveyard", "library"}:
            raise Unsayable("cast from " + step["from"])
        if step.get("once") and by:
            out = self.say("cast free once", by=self.np(by), x=x) + where
        elif step.get("free") and by:
            out = self.say("cast free", by=self.np(by), x=x + where)
        elif step.get("free"):
            raise Unsayable("free spell without a reason")
        elif cost.get("mana"):
            out = self.say("cast", n=self.price(cost), x=x) + where
        else:
            out = self.say("cast nothing", x=x + where)
        extra = [self._part(k, cost, step) for k in cost if k not in {"mana", "pips"}]
        if step.get("untargeted"):
            extra.append(self.say("no target"))
        if step.get("targets"):
            extra.append(self.aim(step))
        return self.join([out, *extra])

    def aim(self, step: Fact) -> str:
        """What to choose as targets."""
        if self.l and [t["is"] for t in step["targets"]] == ["you"]:
            return "ciblez-vous"
        return self.say("choose", x=self.nps(step["targets"], step["actor"]))

    def _part(self, key: str, cost: Fact, step: Fact) -> str:
        me = self.np(step["actor"])
        value = cost[key]
        if key in {"tap", "untap"}:
            return self.say(key, x=me)
        if key in {"tap others", "untap others", "sacrifice", "discard", "exile", "return"}:
            return self.say(key.split()[0], x=self.nps([step["actor"] if r["is"] == "self" else r for r in value]))
        if key == "discard hand":
            return self.say(key)
        if key == "life":
            return self.say("pay life", n=f"{value:g}", s="s" if value > 1 else "")
        if key == "loyalty":
            return self.say("loyalty", n=f"{value:+d}".replace("-", "\N{MINUS SIGN}"), x=me)
        if key == "counters":
            return self.join([self.say("put counter" if c["n"] > 0 else "remove counter", n=self.word(abs(c["n"])) if abs(c["n"]) > 1 else ("a", "un")[self.l], c=c["counter"],
                                       s="s" if abs(c["n"]) > 1 else "", x=me if c["ref"]["is"] == "self" else self.np(c["ref"])) for c in value])
        raise Unsayable("cost " + key)

    @staticmethod
    def _plain(step: Fact, then: Fact | None) -> bool:
        """What follows at once names every target: saying to choose them first adds nothing."""
        if then is None:
            return False
        named: set[Any] = set()
        for c in then["changes"]:
            named |= {(c.get("ref") or {}).get("card"), c["card"] if c["t"] == "make" else None, c["to"]["is"] if isinstance(c.get("to"), Mapping) else None}
            named |= {"opponent"} if c["t"] in {"mill", "lose"} else set()
        return all((t["card"] if t["is"] == "card" else t["is"]) in named for t in step["targets"])

    def _activate(self, step: Fact, then: Fact | None = None) -> str:
        cost, me = step.get("cost") or {}, self.np(step["actor"])
        parts = [self.say("pay", n=self.price(cost))] if cost.get("mana") else []
        both = bool(cost.get("tap")) and [r["is"] for r in cost.get("sacrifice", ())] == ["self"]
        if both:
            parts = [", ".join([*parts, self.say("tap sacrifice", x=me)])]
        parts += [self._part(k, cost, step) for k in cost if k not in {"mana", "pips", "prevented", *(("tap", "sacrifice") if both else ())}]
        used = False
        if cost.get("prevented"):
            by = next((n for n, roles in self.a["roles"].items() if any(r.get("counter") == cost["prevented"] for r in roles)), None)
            if by is None or parts:
                raise Unsayable("prevented cost")
            out = self.say("use for 0", x=me).replace((" for 0", " pour 0")[self.l], "") + ". " \
                + self.sentence(self.say("prevented", by=self.np({"is": "card", "card": by}), c=cost["prevented"]))[:-1]
        elif not parts:
            out = self.say("use for 0", x=me)
        else:
            named = {"tap", "untap", "loyalty"} & cost.keys() or any(r["is"] == "self" for r in cost.get("sacrifice", ())) \
                or any(c["ref"]["is"] == "self" for c in cost.get("counters", ()))
            used = not named
            out = self.join(parts) + ("" if named else self.say("to use", x=me))
        if step.get("granted"):
            out += self.say("granted", by=self.np({"is": "card", "card": step["granted"]}))
        gives = [c for c in step["changes"] if c["t"] == "mana"]
        rest = [c for c in step["changes"] if c["t"] != "mana"]
        if gives:
            out += self.say("used for mana" if used else "for mana", n=self.mana(gives[0]["n"], gives[0]["of"]))
        if step.get("targets") and not self._plain(step, then):
            out = self.join([out, self.aim(step)]) if len(parts) < 2 and not (gives and used) else out + ". " + self.sentence(self.aim(step))[:-1]
        if rest:
            out += ". " + self.sentence(self.join(self.clauses(rest, step, False)))[:-1]
        return out

    # -- what happens ---------------------------------------------------------------------------------------------

    def clauses(self, changes: Sequence[Fact], step: Fact, acting: bool) -> list[str]:
        """One clause for each kind of change. `acting`: the card is the subject, else what it touches is."""
        actor = step.get("actor") or {}
        subject = self.np(actor) if acting else None
        groups: dict[tuple[Any, ...], list[Fact]] = {}
        for c in changes:
            if c["t"] == "make":
                key: tuple[Any, ...] = ("make",)
            elif c["t"] == "move":
                key = ("move", c["from"], c["to"], c["tapped"], tuple(c["counters"].items()), (c["ref"].get("id") == actor.get("id")) if acting else None)
            elif c["t"] in {"untap", "tap", "blink", "counters"}:
                key = (c["t"], c.get("counter"), c.get("n"))
            else:
                key = (c["t"], len(groups))
            groups.setdefault(key, []).append(c)
        return [self._clause(key[0], group, subject, actor) for key, group in groups.items()]

    def _clause(self, kind: str, group: Sequence[Fact], s: NP | None, actor: Fact) -> str:
        c = group[0]
        refs = [g["ref"] for g in group if "ref" in g]
        x = self.nps(refs, actor) if refs and kind not in {"make"} else NP("")
        v = self.verb(len({r.get("id") for r in refs}) > 1)
        own = len(refs) == 1 and refs[0].get("id") is not None and refs[0].get("id") == actor.get("id")

        if own and s is None and kind != "make":
            x = NP(self.say("it"))

        def two(key: str) -> str:
            return self.say(key, s=s, x=x) if s is not None and not own and key in W else self.say(key + " self", x=x, **v)

        if kind == "make":
            return self.say("get", x=self._made(group))
        if kind == "move":
            way = {"hand": "to hand", "battlefield": "to play", "graveyard": "to graveyard", "exile": "to exile", "library": "to library"}.get(c["to"])
            if way is None:
                raise Unsayable("move to " + c["to"])
            out = two(way)
            for counter, n in c["counters"].items():
                if counter != "loyalty":
                    out += self.say("with counters", n=self.word(n) if n > 1 else ("a", "un")[self.l], c=counter, s="s" if n > 1 else "")
            return out + (self.say("tapped") if c["tapped"] else "")
        if kind in {"blink", "untap", "tap"}:
            return two({"blink": "blink", "untap": "untaps", "tap": "taps"}[kind])
        if kind in {"draw", "mill", "selfmill"}:
            return self.say(kind, n=self.cards(c["n"]) if kind == "draw" else self.top(c["n"]))
        if kind == "damage":
            to = NP(("itself", "lui-même")[self.l]) if c["to"].get("id") is not None and c["to"].get("id") == actor.get("id") else self.np(c["to"])
            if self.l and to == "lui-même":
                return self.say("hurts itself", s=self.np(actor), n=f"{c['n']:g}", point=self.points(c["n"], True))
            return W["damage"][self.l].replace("{x.a}", "à {x}").format(s=self.np(actor), n=f"{c['n']:g}", x=to, point=self.points(c["n"], True))
        if kind in {"lose", "life"}:
            key = "lose" if kind == "lose" else "gain life" if c["n"] > 0 else "lose life"
            return self.say(key, n=f"{abs(c['n']):g}", point=self.points(abs(c["n"])))
        if kind == "mana":
            if c["n"] < 0:
                return self.say("payment", n=f"{-c['n']:g} mana", x=self.np(actor))
            if c.get("lands"):
                return self.say("lands back") if c["lands"] == "back" else self.say("lands", k=self.word(c["n"]), n=self.mana(c["n"]))
            if c.get("each") and (c.get("job") or c.get("more")):
                return self.say("mana each", n=self.mana(1, dict.fromkeys(c["of"], 1)))
            return self.say("mana by creature" if c.get("each") else "mana", n=self.mana(c["n"], c["of"]))
        if kind == "discard" and c["to"]["is"] == "you":
            return self.say("discards", n=self.cards(c["n"]))
        if kind == "counters":
            n = abs(c["n"])
            words = {"n": self.word(n) if n > 1 else ("a", "un")[self.l], "c": c["counter"], "pl": "s" if n > 1 else "", "x": x}
            if c["n"] < 0 and c["counter"] == "-1/-1" and c.get("by") == "putCounters" and actor and not own:
                return self.say("cancel", s=self.np(actor), **words)
            if c["n"] < 0:
                return self.say("counters off", **words, **v)
            me = NP(("itself", "lui-même")[self.l])
            others = [r for r in refs if r.get("id") != actor.get("id")]
            mine = me if own else self.join([me, self.nps(others, actor)]) if len(others) < len(refs) else x
            return self.say("counters", s=self.np(actor), **{**words, "x": mine})
        if kind == "boost":
            return self.say("boost", x=x, k=f"{c['p']:+d}/{c['n']:+d}", **v)
        if kind == "attach":
            return self.say("attach", x=x, y=self.np(c["to"]))
        if kind == "keyword":
            word = str(c["is"])
            if self.l and word not in KEYWORDS:
                raise Unsayable("keyword " + word)
            return self.say("keyword", x=x, k=KEYWORDS[word] if self.l else word, **v)
        if kind == "colour":
            return self.say("colour", x=x, k=COLOURS[c["is"]][self.l])
        if kind == "copyspell":
            out = self.say("copyspell own" if c["card"] == actor.get("card") else "copyspell", s=self.np(actor), x=self.np({"is": "card", "card": c["card"]}))
            if self.l and [t["is"] for t in c["targets"]] == ["you"]:
                return out + ". Ciblez-vous pour la copie"
            return out + (self.say("copyspell choose", y=self.nps(c["targets"])) if c["targets"] else "")
        if kind in {"turn", "venture"} and c["n"] == 1:
            return self.say(kind)
        raise Unsayable(kind + " " + str(c.get("kind") or ""))

    def _made(self, group: Sequence[Fact]) -> NP:
        """Copies and tokens created together."""
        copies = [c for c in group if c["copy"]]
        hasty = all(c["haste"] for c in copies)
        total: dict[tuple[str, bool], int] = {}
        for c in group:
            total[c["card"], c["copy"]] = total.get((c["card"], c["copy"]), 0) + c["n"]
        out: list[str] = []
        if copies and all(c.get("all") for c in copies):
            out.append("une copie de chacune de vos créatures" + (", avec la célérité" if hasty else "") if self.l
                       else f"a {'hasty ' if hasty else ''}copy of each of your creatures")
        else:
            for (card, copy), n in total.items():
                if copy:
                    name = NP(self.names.get(card, card))
                    out.append((f"{self.word(n) if n > 1 else 'une'} copie{'s' if n > 1 else ''} {name.de}" + (" avec la célérité" if hasty else "")) if self.l
                               else f"{self.word(n) if n > 1 else 'a'} {'hasty ' if hasty else ''}cop{'ies' if n > 1 else 'y'} of {name}")
        for (card, copy), n in total.items():
            if not copy:
                size, kind = self.token(card)
                number = self.word(n) if n > 1 else ("un" if self.l else "an" if (size or kind)[:1] in "AEIOU8" else "a")
                out.append(f"{number} jeton{'s' if n > 1 else ''} {kind}{' ' + size if size else ''}" if self.l
                           else f"{number} {size + ' ' if size else ''}{kind}{' token' if not size else ''}{'s' if n > 1 else ''}")
        return self.join(out)

    def _subject(self, changes: Sequence[Fact], step: Fact) -> str:
        """The clauses of a trigger, all said of its card, named once."""
        me = self.np(step["actor"])
        said: list[str] = []
        others: list[str] = []
        for clause in self.clauses(changes, step, True):
            head, dot, tail = clause.partition(". ")
            bare = head[len(me) + 1:] if head.startswith(me + " ") else next((re.sub(a, b, head) for a, b in CAUSED if re.match(a, head)), None)
            (others if bare is None else said).append((head if bare is None else bare) + dot + tail)
        if not said:
            return self.join(others)
        return self.join([f"{me} {self.join(said)}", *others])

    def outcome(self, step: Fact, late: bool, chosen: set[Any] | None = None, named: bool = True) -> list[str]:
        """The sentences of what resolves. `chosen`: the cards the sentence before has just named. `named`: say which
        card does it."""
        item, changes = step.get("item"), step["changes"]
        paid = [c for c in changes if c.get("by") == "payment"]
        rest = [c for c in changes if c.get("by") != "payment" and c["t"] != "ends"]
        out: list[str] = []
        if rest:
            if item == "trigger" or item == "ability" and named:
                line = self._subject(rest, step)
                if when := self._moment(step):
                    line = self.say(when, x=line)
            elif chosen is not None and [c["t"] for c in rest] == ["blink", "blink"] and {c["ref"].get("card") for c in rest} == chosen:
                line = self.say("both")
            else:
                line = self.join(self.clauses(rest, step, rest[0]["t"] in {"damage", "copyspell"}))
            if paid:
                line = self.say("payment", n=self.plain(-sum(c["n"] for c in paid))) + (" : " if self.l else ": ") + line
            if late and item in {"spell", "copy"}:
                line = self.say("resolves", x=("The copy", "La copie")[self.l] if item == "copy" else self.np({"is": "card", "card": step["card"]})) + (" : " if self.l else ": ") + line
            out.append(line)
        elif paid:
            raise Unsayable("payment for nothing")
        return out + self.rules(step)

    def _moment(self, step: Fact) -> str | None:
        """Why the ability triggers, when it is the card's own coming or going."""
        when = step.get("when") or {}
        if not when.get("self") or step["actor"].get("which"):
            return None
        events = set(when["events"])
        if step["zone"] == "battlefield" and events & {"enterBattlefield", "permanentEntered"}:
            return "arriving"
        if step["zone"] in {"graveyard", "exile"} and events & {"permanentLeftBattlefield", "permanentDied"}:
            return "leaving"
        return None

    def rules(self, step: Fact) -> list[str]:
        out = []
        for fact in step["after"]:
            if fact["t"] == "legend":
                name = fact["ref"]["card"]
                out.append(self.say("legend", x=NP(self.names.get(name, name))))
                if fact["fresh"]:
                    out.append(self.say("fresh free" if name in self.freely else "fresh"))
            elif fact["t"] == "dies":
                out.append(self.say("dies", x=self.np(fact["ref"])))
            else:
                raise Unsayable(fact["t"])
        for ref in step.get("renewed") or []:
            out.append(self.say("renewed free" if ref["card"] in self.freely else "renewed", x=self.np(ref)))
        return out

    # -- the lines ------------------------------------------------------------------------------------------------

    def lines(self, steps: Sequence[Fact]) -> list[str]:
        """The steps to follow: one for each thing the player does, with what it brings."""
        steps = self.together([self._other(steps, i) for i in range(len(steps))])
        items: list[list[str]] = []
        i = 0
        while i < len(steps):
            step = steps[i]
            if step["do"] == "opening":
                key = step["how"] + " opening"
                if key not in W:
                    raise Unsayable(key)
                items.append([self.say(key, x=self.np(step["actor"]) if step.get("actor") else "")])
            elif step["do"] in {"cast", "activate"}:
                follow = steps[i + 1] if i + 1 < len(steps) else None
                merged = step["do"] == "activate" and follow is not None and follow["do"] == "resolve" and follow.get("item") == "ability" \
                    and follow["actor"].get("id") == step["actor"].get("id")
                text = [self.action(step, follow if merged else None)]
                if step.get("untargeted") and any(c["t"] == "copyspell" and c["targets"] and c["card"] == step["actor"].get("card")
                                                  for s in [*self.a["setup"], *self.a["loop"]] for c in s["changes"]):
                    raise Unsayable("a copy with more targets than its spell")
                if step["do"] == "cast" and self._held(steps, i):
                    text.append(self.say("hold"))
                elif step["do"] == "activate" and follow is not None and follow["do"] == "resolve" and follow.get("item") in {"ability", "copy"} \
                        and follow["actor"].get("id") == step["actor"].get("id"):
                    if follow["item"] == "copy":
                        text[0] += self.say("copy cast", x=self.np({"is": "card", "card": follow["card"]}))
                        text += self.outcome(follow, False)
                    else:
                        first, *more = self.outcome(follow, False, None, "prevented" in (step.get("cost") or {}))
                        text[0] += (". " + self.sentence(first)[:-1]) if ". " in text[0] else (" : " if self.l else ": ") + first
                        text += more
                    i += 1
                items.append(text)
            elif step.get("item") != "permanent":
                late = step.get("item") == "spell" and (i == 0 or steps[i - 1]["do"] != "cast" or steps[i - 1]["actor"].get("card") != step["card"])
                late = late or step.get("item") == "copy" and (i == 0 or steps[i - 1].get("item") != "spell")
                last = steps[i - 1] if i else None
                chosen = {t.get("card") for t in last.get("targets") or []} if last is not None and last["do"] == "cast" and not late else None
                said = [step["many"]] if "many" in step else self.outcome(step, late, chosen)
                if items and len(items[-1]) + len(said) <= 3:
                    items[-1] += said
                elif said:
                    items.append(said)
            i += 1
        lines = [self.smooth(" ".join(self.sentence(t) for t in item)) for item in items]
        out: list[str] = []
        times = 1
        for index, line in enumerate(lines):
            if index + 1 < len(lines) and lines[index + 1] == line:
                times += 1
                continue
            out.append(line if times == 1 else line + " " + self.sentence(self.say("twice", n=self.word(times))).replace("two times", "twice"))
            times = 1
        return out

    @staticmethod
    def _other(steps: Sequence[Fact], index: int) -> Fact:
        """While a card is being cast, a second one of the same name is `the other`."""
        step, last = steps[index], steps[index - 1] if index else None
        if last is None or last["do"] != "cast" or step["do"] != "resolve":
            return step
        return {**step, "changes": [{**c, "ref": {**c["ref"], "which": "other"}} if "ref" in c and c["ref"].get("card") == last["actor"].get("card")
                                    and c["ref"].get("id") != last["actor"].get("id") else c for c in step["changes"]]}

    def together(self, steps: Sequence[Fact]) -> list[Fact]:
        """Several new copies of one card that each return something: one sentence for all of them."""
        def alike(step: Fact) -> bool:
            return step["do"] == "resolve" and step.get("item") == "trigger" and step["actor"].get("which") == "a new" and not step["after"] \
                and not step.get("renewed") and [(c["t"], c.get("to")) for c in step["changes"]] == [("move", "hand")]
        out: list[Fact] = []
        i = 0
        while i < len(steps):
            group = [steps[i]]
            while alike(steps[i]) and i + len(group) < len(steps) and alike(more := steps[i + len(group)]) and more["actor"]["card"] == steps[i]["actor"]["card"] \
                    and more["actor"]["id"] not in {s["actor"]["id"] for s in group}:
                group.append(more)
            if len(group) > 1:
                name = NP(self.names.get(steps[i]["actor"]["card"], steps[i]["actor"]["card"]))
                said = self.say("many hands", n=self.word(len(group)), s=name, x=self.nps([c["ref"] for s in group for c in s["changes"]]))
                out.append({**steps[i], "many": said})
            else:
                out.append(steps[i])
            i += len(group)
        return out

    @staticmethod
    def _held(steps: Sequence[Fact], index: int) -> bool:
        """The player acts again before this spell resolves."""
        for step in steps[index + 1:]:
            if step["do"] == "resolve" and step["actor"].get("id") == steps[index]["actor"].get("id"):
                return False
            if step["do"] in {"cast", "activate"}:
                return True
        return False

    # -- around the loop ------------------------------------------------------------------------------------------

    def need(self) -> str:
        start, parts = self.a["start"], []
        extra = {"a basic land": ("a basic land", "un terrain de base"), "another creature": ("another creature", "une autre créature")}

        def listed(names: Sequence[str]) -> NP:
            out = []
            for n in dict.fromkeys(names):
                many = names.count(n)
                name = extra[n][self.l] if n in extra else self.names.get(n, n)
                out.append((f"{self.word(many)} copies of {name}" if not self.l else f"{self.word(many)} exemplaires {NP(name).de}") if many > 1 else name)
            return self.join(out)
        zones = [("battlefield", "in play"), ("others", "in play"), ("hand", "in hand"), ("graveyard", "in graveyard"), ("library", "on library")]
        merged = {**start, "battlefield": [*start.get("battlefield", []), *start.get("others", [])], "others": []}
        for zone, key in zones:
            if merged.get(zone):
                parts.append(self.say(key, x=listed(merged[zone])))
        for zone, key in (("under", "under"), ("attached", "attached")):
            parts += [self.say(key, x=listed([a]), y=self.np({"is": "extra", "card": b}) if b in extra else listed([b])) for a, b in start.get(zone, [])]
        out = self.sentence(", ".join(parts))
        if self.a["awake"]:
            out += " " + self.sentence(self.say("awake", x=self.join([self.names.get(n, n) for n in self.a["awake"]]), must="doit" if len(self.a["awake"]) == 1 else "doivent"))
        if lands := self.a["lands"]:
            out += " " + self.sentence(self.say("lands needed", n=self.word(lands), s="s" if lands > 1 else ""))
        return out

    def mana_line(self) -> str:
        mana = self.a["mana"]
        first = self.say("mana to start", n=self.price(mana)) if mana["n"] else self.say("none")
        ready = [*self.a["start"].get("battlefield", []), *(a for a, _ in self.a["start"].get("attached", []))]
        priced = [(self.names.get(n, n), self.a["costs"][n]) for n in dict.fromkeys(ready) if self.a["costs"].get(n)]
        costs = [f"{x} {n}" if i else self.say("costs", x=x, n=n) for i, (x, n) in enumerate(priced)]
        return " ".join(self.sentence(t) for t in [first, *([self.join(costs)] if costs else [])])

    def jobs(self) -> list[list[str]]:
        out = []
        for name, roles in self.a["roles"].items():
            try:
                said = self.job(name, roles)
            except Unsayable:
                said = ""
            if said:
                out.append([name, self.sentence(said)])
        return out

    def job(self, name: str, roles: Sequence[Fact]) -> str:
        kinds = [r["r"] for r in roles]
        if "permission" in kinds:
            role = next(r for r in roles if r["r"] == "permission")
            if name in self.freely:
                again = any(f["t"] == "legend" and f["ref"]["card"] == name for s in self.a["loop"] for f in s["after"])
                back = any(r["card"] == name for s in self.a["loop"] for r in s.get("renewed") or [])
                word = {"Instant": ("instant", "éphémère"), "Sorcery": ("sorcery", "rituel")}
                kinds_ = [word[k][self.l] for k in role["kinds"] if k in word] if all(k in word for k in role["kinds"]) else []
                what = (" or ", " ou un ")[self.l].join(kinds_) if kinds_ else ("spell", "sort")[self.l]
                return self.say("job free", k=f"un {what}" if self.l else what) + (self.say("job free new") if again else self.say("job free again") if back else "")
            x = self.np({"is": "card", "card": role["of"]})
            return self.say("job permission", x=x) if role["free"] and role["from"] == "hand" else self.say("job cast from", x=x, z=self.say("from " + role["from"]))
        if "grants" in kinds:
            to = next((s["actor"] for s in [*self.a["setup"], *self.a["loop"]] if s.get("granted") == name), None)
            return self.say("job grants", x=self.np({**to, "which": None})) if to and to["is"] == "card" else self.say("job grants any")
        steps = [r["step"] for r in roles if r["r"] == "does"]
        steps = [s for s in steps if s in self.a["loop"]] or steps
        if steps:
            return self._does(steps)
        static = next((r for r in roles if r["r"] == "static"), None)
        if static is not None:
            if static["kind"] == "reduceCastingCost":
                return self.say("job cheaper")
            if static["kind"] in {"preventCounters", "replaceEventQuantity"} and static["counter"]:
                return self.say("job no counter", c=static["counter"])
        if (counted := next((r for r in roles if r["r"] == "counted"), None)) is not None:
            if counted["n"] and counted["type"] in TYPES:
                return self.say("job counted", n=self.word(counted["n"]), k=TYPES[counted["type"]][self.l])
            return self.say("job counted by", x=self.np({"is": "card", "card": counted["for"]}))
        if (used := next((r["step"] for r in roles if r["r"] == "used"), None)) is not None:
            return self._used(name, used, roles)
        if (given := next((r for r in roles if r["r"] == "given"), None)) is not None:
            return self.say("job given again" if given["again"] else "job given")
        return ""

    def _used(self, name: str, step: Fact, roles: Sequence[Fact]) -> str:
        cost = step.get("cost") or {}
        n = self.say("for price", n=self.price(cost)) if cost.get("mana") else self.say("for free")
        if step["do"] == "cast":
            return self.say("job given again" if any(r["r"] == "given" for r in roles) else "job recast")
        if step.get("granted"):
            return self.say("job tapped", by=self.np({"is": "card", "card": step["granted"]}))
        copied = next((s["card"] for s in self.a["loop"] if s.get("item") == "copy" and s["actor"].get("card") == name), None)
        if copied:
            return self.say("job copy", x=self.np({"is": "card", "card": copied}), n=n)
        if cost.get("sacrifice"):
            return self.say("job outlet", x=self.nps([{**r, "which": None} for r in cost["sacrifice"]]), n=n)
        if step.get("targets"):
            return self.say("job choose", x=self.nps(step["targets"]), n=n)
        return ""

    def _does(self, steps: Sequence[Fact]) -> str:
        """What the card does by itself, without naming it."""
        said: dict[str, set[str]] = {}
        moved = [{(c["ref"].get("card"), c["from"], c["to"]) for c in s["changes"] if c["t"] == "move"} for s in steps]
        if any(len({(f, t) for _, f, t in m} & {("graveyard", "battlefield"), ("battlefield", "graveyard")}) == 2 for m in moved):
            both = {n for m in moved for n, _, _ in m if n}
            if all("Artifact" in self.a["types"].get(n, "") for n in both):
                return self.say("job swap")
            return self.say("job swap any", x=self.join([self.names.get(n, n) for n in sorted(both)]))
        if len(steps) > 1 and all([(c["t"], c.get("from"), c.get("to")) for c in s["changes"]] == [("move", "graveyard", "hand")] for s in steps):
            steps = [{**steps[0], "changes": [c for s in steps for c in s["changes"]]}]
        for step in steps:
            changes = [{**c, "job": True, **({"ref": {**c["ref"], "which": None}} if "ref" in c else {}), **({"targets": []} if "targets" in c else {})}
                       for c in step["changes"] if c.get("by") != "payment" and c["t"] not in {"attach", "ends"}]
            if not changes:
                continue
            line = self._bare(changes, step)
            if step["do"] == "activate" and (step.get("cost") or {}).get("mana"):
                line += " " + self.say("for price", n=self.price(step["cost"]))
            moment = self._moment({**step, "actor": {**step["actor"], "which": None}}) if step.get("item") == "trigger" else None
            said.setdefault(line, set()).add(moment or "")
        out = []
        for line, moments in list(said.items())[:2]:
            when = "when both" if {"arriving", "leaving"} <= moments else "when enters" if "arriving" in moments else "when leaves" if "leaving" in moments else None
            out.append(line + (self.say(when) if when else ""))
        return ". ".join(self.sentence(o)[:-1] for o in out)

    def _bare(self, changes: Sequence[Fact], step: Fact) -> str:
        """The clauses of the card with its name taken off: `Returns the spell to your hand`."""
        name = "\0"
        actor = {**(step.get("actor") or {}), "which": None}
        if step.get("item") == "copy" and step.get("card") in self.names:
            actor["card"] = step["card"]
        self.names, kept = {**self.names, actor.get("card", ""): name}, self.names
        try:
            clauses = self.clauses(changes, {**step, "actor": actor}, True)
        finally:
            self.names = kept
        out = []
        for clause in clauses:
            if clause.startswith(name + " "):
                out.append(clause[2:])
            else:
                turned = next((re.sub(a, b, clause) for a, b in CAUSED if re.match(a, clause)), None)
                if turned is None:
                    raise Unsayable("job")
                out.append(turned)
        line = self.join(out)
        if name in line:
            raise Unsayable("job")
        return line

    def chain(self) -> list[list[str]]:
        """The loop as links: the card, and what it brings."""
        out: list[list[str]] = []
        for step in self.a["loop"]:
            links = [(step["with"]["card"], self.say("ch free"))] if step.get("with") and step.get("free") else []
            owner = step.get("granted") or step.get("card") or (step.get("actor") or {}).get("card")
            links += [(owner, w) for w in self._links(step)[:1]]
            out += [[n, w] for n, w in links if n in self.a["types"]]
        return out

    def _links(self, step: Fact) -> list[str]:
        out: list[str] = []
        order = ("make", "blink", "damage", "lose", "turn", "mill", "draw", "selfmill", "venture", "copyspell", "move", "untap", "mana", "counters", "life")
        changes = sorted((c for c in step["changes"] if c["t"] in order and c.get("by") not in {"payment", "resolve"}), key=lambda c: order.index(c["t"]))
        for c in changes:
            same = [{**d["ref"], "which": None} for d in changes if d["t"] == c["t"] and "ref" in d and d.get("to") == c.get("to")]
            x = self.nps(same) if same else NP("")
            n = c.get("n") or 0
            if c["t"] == "make":
                out.append(self.say("ch copyall") if c.get("all") else self._made([{**d, "haste": False} for d in changes if d["t"] == "make"]))
            elif c["t"] == "move":
                key = {"hand": "ch hand", "battlefield": "ch play", "graveyard": "ch grave"}.get(c["to"])
                if key:
                    out.append(self.say(key, x=x))
            elif c["t"] == "copyspell":
                out.append(self.say("ch copyspell", x=self.np({"is": "card", "card": c["card"]})))
            elif c["t"] == "mana" and n > 0:
                out.append(self.say("ch mana each") if c.get("more") else self.mana(n))
            elif c["t"] in {"blink", "untap"}:
                out.append(self.say("ch " + c["t"], x=x, s="s" if len(same) > 1 else ""))
            elif c["t"] in {"draw", "mill", "selfmill"}:
                out.append(self.say("ch cards" if c["t"] == "draw" else "ch mill", n=self.cards(n)))
            elif c["t"] in {"damage", "lose", "life"} and n > 0:
                out.append(self.say("ch " + c["t"], n=f"{n:g}", point=self.points(n, c["t"] == "damage")))
            elif c["t"] in {"venture", "turn"}:
                out.append(self.say("ch room" if c["t"] == "venture" else "ch turn"))
            elif c["t"] == "counters" and n > 0:
                out.append(self.say("ch counter", c=c["counter"]))
        return out

    # -- what it is for -------------------------------------------------------------------------------------------

    def creatures(self) -> bool:
        return any(c["creature"] for s in self.a["loop"] for c in s["changes"] if c["t"] == "make")

    def main(self) -> str:
        gain = self.a["gain"]
        order = ("turns", "damage", "mill", "tokens", "mana", "draws", "selfMill", "ventures", "life", "counters", "power", "casts")
        best = next((k for k in order if gain.get(k) and (k != "tokens" or self.creatures())), None)
        if best is None:
            raise Unsayable("gain " + ", ".join(gain))
        return best

    def result(self) -> str:
        best = self.main()
        return RESULTS["hasty" if best == "tokens" and self.a["hasty"] else best][self.l]

    def more(self, kind: str) -> bool:
        """What grows with my creatures, in a loop that copies them all."""
        return kind == "tokens" or kind == "mana" and any(c.get("each") for s in self.a["loop"] for c in s["changes"])

    def gives(self) -> list[str]:
        out = []
        for kind, n in self.a["gain"].items():
            at = ("at least ", "au moins ")[self.l] if kind == "tokens" and self.a["growth"] or self.a["swells"] and self.more(kind) else ""
            words = {"s": "s" if n > 1 else "", "at": at, "h": (("hasty ", ", avec la célérité")[self.l] if kind == "tokens" and self.a["hasty"] else ""),
                     "point": self.points(n, kind == "damage"), "n": f"{n:g}"}
            if kind in {"draws", "mill", "selfMill"}:
                words["n"] = self.cards(n)
            elif kind == "mana":
                words["n"] = self.mana(n)
            key = "g artifacts" if kind == "tokens" and not self.creatures() else "g " + kind
            if kind == "damage" and not any(c["t"] == "damage" for s in self.a["loop"] for c in s["changes"]):
                key, words["point"] = "g lose", self.points(n)
            if key not in W:
                raise Unsayable(key)
            out.append(self.sentence(self.say(key, **words))[:-1])
        return out

    def after(self) -> str:
        steps = [*self.a["setup"], *self.a["loop"]]
        ways = {c["way"] for s in steps for c in s["changes"] if c["t"] == "ends"}
        out = [self.say("ends " + w) for w in sorted(ways)]
        out += [self.say("waiting", x=self.names.get(n, n)) for n in dict.fromkeys(self.a["waiting"])]
        if self.a["growth"]:
            out.append(self.say("growth", a=self.word(self.a["growth"]["first"]), b=self.word(self.a["growth"]["next"])))
        elif self.a["swells"]:
            out.append(self.say("swells"))
        if self.a["gain"].get("draws"):
            out.append(self.say("library"))
        if self.a["gain"].get("ventures"):
            out += self.rooms()
            if self.a["dungeon"]:
                out.append(self.say("no dungeon", x=self.a["dungeon"]))
        if not {"damage", "mill", "tokens", "turns", "ventures"} & self.a["gain"].keys():
            out.append(self.say("no win"))
        return " ".join(self.sentence(t) for t in out)

    def rooms(self) -> list[str]:
        """The way through the dungeon, room by room; only what the rooms of the evidence say."""
        dungeon = self.a.get("rooms")
        if dungeon is None:
            return [self.say("rooms")]
        rooms = dungeon["rooms"]
        out = [self.say("rooms all", x=dungeon["name"], y=self.join([r["room"] for r in rooms]))]
        for room in rooms:
            gives, does = room["gives"], []
            if gives.get("damage"):
                does.append(self.say("lose", n=f"{gives['damage']:g}", point=self.points(gives["damage"])))
            if gives.get("life"):
                does.append(self.say("gain life", n=f"{gives['life']:g}", point=self.points(gives["life"])))
            if gives.get("draws"):
                does.append(self.say("draw", n=self.cards(gives["draws"])))
            if does and room is rooms[-1]:
                turned = [next(re.sub(a, b, d) for a, b in CAUSED if re.match(a, d)) for d in does]
                out.append(self.say("room last", x=room["room"], does=self.join(turned)))
            elif does:
                out.append(self.say("room of", x=room["room"], does=self.join(does)))
        return out

    def finish(self, finishers: Sequence[Fact] = ()) -> list[dict[str, Any]]:
        """How it ends the game: by itself, then with the storm cards the detector tried after it."""
        best, out = self.main(), []
        own = {"damage": "f damage", "mill": "f mill"}.get(best) or (("f haste" if self.a["hasty"] else "f wait") if best == "tokens" else None)
        if own:
            out.append({"card": None, "status": "proven", "text": self.sentence(self.say(own))})
        if best == "ventures" and self.a.get("rooms"):
            total = {k: sum(r["gives"].get(k, 0) for r in self.a["rooms"]["rooms"]) for k in ("damage", "draws")}
            if total["damage"]:
                text = self.say("f rooms", n=f"{total['damage']:g}") + (self.say("f rooms draw", n=self.cards(total["draws"])) if total["draws"] else "")
                out.append({"card": None, "status": "found", "text": self.sentence(text)})
        made = {k for s in self.a["loop"] for c in s["changes"] if c["t"] == "mana" for k in c["of"]}
        for f in finishers:
            if f.get("by") == "each loop" and not f.get("proved"):
                out.append({"card": f["card"], "status": "found", "text": self.sentence(self.say("f each", x=self.say("f each cast")))})
            if f.get("by") == "each loop" and f.get("proved"):
                at = ("at least ", "au moins ")[self.l] if self.a["swells"] else ""
                each = [self.say("f each " + k, n=self.top(n) if k == "mill" else at + f"{n:g}", point=self.points(n), s="s" if n > 1 else "")
                        for k, n in f["gives"].items() if k in {"damage", "mill", "tokens", "power", "counters"} or k == "turns" and n == 1]
                if each:
                    said = [self.say("f each", x=self.join(each))]
                    if not f["gives"].keys() & {"damage", "mill", "turns"}:
                        said.append(self.say(("f one " if f["gives"].get("tokens") == 1 and not at else "f now ") + f["haste"]) if f.get("haste") else self.say("f grown"))
                    out.append({"card": f["card"], "status": "proven", "text": " ".join(map(self.sentence, said))})
            if f.get("by") != "storm":
                continue
            symbols = re.findall(r"\{(.+?)\}", str(f["cost"]))
            pips = [s for s in symbols if s in COLOURS and s != "C"]
            price = sum(int(s) if s.isdigit() else 1 for s in symbols)
            text = self.say("f storm", n=self.price({"mana": price, "pips": {p: pips.count(p) for p in dict.fromkeys(pips)}}))
            lack = [COLOURS[p][self.l] for p in dict.fromkeys(pips) if p not in made and "*" not in made]
            if lack and self.a["gain"].get("mana"):
                text += self.say("f colour", k=self.join(lack))
            out.append({"card": f["card"], "status": "proven" if f.get("proved") else "found", "text": self.sentence(text)})
        return out

    def smooth(self, line: str) -> str:
        """The same line, without a card named twice in a row. Only names change: into `it`, `which`, or one verb
        more for the same subject."""
        it, which, also, comes, arriving, twice = (("it", "which", "and", "comes(?: back)? into play", "As it comes into play", "twice"),
                                                   ("il", "qui", "et", "(?:revient|arrive) en jeu", "En arrivant en jeu", "deux fois"))[self.l]
        one = f"(?:(?! {also} )[^.:])"  # Inside one clause: nothing after an `and` has the same subject for sure.
        for name in map(re.escape, sorted({*self.names.values(), *(self.np({"is": "extra", "card": e}) for e in ("a basic land", "another creature"))}, key=len, reverse=True)):
            line = re.sub(rf"\b({name} {comes}{one}*)\. {arriving}, {name} ", rf"\1 {also} ", line)
            line = re.sub(rf"((?:^|[.:] ){name} ({one}+))\. {name} \2\.", rf"\1, {twice}.", line)
            line = re.sub(rf"\b((?:on|sur) {name})\. {name} (?!{comes})(?=[a-z])", rf"\1, {which} ", line)
            line = re.sub(rf"((?:^|[.:] ){name} (?!{comes}){one}+)\. {name} (?!{comes})(?=[a-z])", rf"\1 {also} ", line)
            line = re.sub(rf"((?:choose|choisissez) {name})(?: ?:|\.) {name} (?=[a-z])", rf"\1, {which} ", line, flags=re.I)
            line = re.sub(rf"({name} ?: ){name} (?=[a-z])", rf"\1{it} ", line)
            line = re.sub(rf"(choose {name}\. [^.:]+? copies ){name}\. ", r"\1it. ", line)
            line = re.sub(rf"(choisissez {name}\. [^.:]+?) copie {name}\. ", r"\1 le copie. ", line)
            line = re.sub(rf"\b(new {name} [^.:]+?(?:\. Choose )?the original) {name}\b", r"\1", line)
            line = re.sub(rf"(nouvelle copie (?:de |d'){name} [^.:]+?(?:\. Choisissez )?)l'exemplaire d'origine (?:de |d'){name}(?!\w)", r"\1l'original", line)
        return line


def text(account: Fact, language: str = "en", finishers: Sequence[Fact] = ()) -> dict[str, Any]:
    """The words of a combo. `unsaid` holds what could not be put in words: the steps are then left out."""
    voice = Voice(account, language)
    out: dict[str, Any] = {"unsaid": None, "setup": [], "loop": []}
    try:
        setup, loop = voice.lines(account["setup"]), voice.lines(account["loop"])
        first = setup or loop
        if account["yours"] and account["setup"][:1] != [] and account["setup"][0]["do"] != "opening" or account["yours"] and not setup:
            first[0] = voice.sentence(voice.say("your turn", x=first[0][:1].lower() + first[0][1:]))
        if len(loop) == 1:
            again = ("Repeat", "Recommencez")[voice.l]
            loop[-1] += f" {again}."
        else:
            loop[-1] += " " + voice.sentence(voice.say("again"))
        out.update(setup=setup, loop=loop, after=voice.after())
    except Unsayable as reason:
        out["unsaid"] = str(reason)
    out.update(result=voice.result(), need=voice.need(), mana=voice.mana_line(), gives=voice.gives(), jobs=voice.jobs(), chain=voice.chain(),
               finish=voice.finish(finishers))
    return out
