"""Horaires en dur (CONNECTOR=horaires) : les postes de Rudy, Léa, Luis et Caroline, et la poubelle.

Avec KIDSYNC_URL (ou KIDSYNC_FILE), le même passage publie aussi les inscriptions MJC des enfants
(voir kidsync.py) : un seul conteneur pour tout ce qui va dans l'agenda de l'affichage.

Contrairement à Silae, la source est un fichier du dépôt (donnees/horaires.json,
format repris d'AbView) : l'agenda en est la copie exacte. Une modification
n'est pas marquée « (modifié) », un poste retiré du fichier est retiré de
l'agenda, et aucun mail n'est envoyé.

Calcul repris d'AbView (calendarStore.ts) pour ne rien changer à l'affichage :
- « fixed » : mêmes horaires chaque semaine, par jour ;
- « shift » : rotation sur plusieurs semaines. La position dans le cycle vient
  de `cycleAnchor` (semaine de référence) ou, à défaut, de `offset`. Une semaine
  de `weekOverrides` remplace la rotation, et `exceptions` remplace les horaires
  d'un jour (une liste vide : pas de poste ce jour-là) ;
- « allday » : journée entière certains jours (la poubelle du jeudi), avec en option
  une alternance par parité de semaine (`alternating`, Jaune / Noire) qui donne le poste.
  Sa catégorie vient du champ `categorie`. Avec `hours` (ex. ["20:00-20:30"]), l'événement a
  une heure au lieu d'être sur la journée : la poubelle, le jeudi soir, avec ses rappels.
La couleur Google Agenda est EVENT_COLOR_ID (Paon, le travail) ; une personne peut
la remplacer par son champ `couleur` ("" : pas de couleur, ex. la poubelle).
Les vacances (donnees/vacances.json, voir vacances.py) retirent les jours
concernés de la génération : aucun poste créé, et l'événement déjà présent
dans l'agenda pour ce jour est supprimé par la comparaison exacte.
Les exceptions (donnees/exceptions.json, voir exceptions.py) changent les heures d'un
jour donné pour une personne : le poste reste celui du planning, sauf un jour de repos
où l'exception crée un créneau « Travail ». Les vacances restent prioritaires.
Pas de notification, sauf `rappels` (minutes avant le début ; pour une journée
entière, avant minuit). La poubelle en a : à 20h le soir de la sortie, avec des rappels 1 h et 30 min avant.
Les semaines sont numérotées à l'ISO, combinées avec l'année civile, comme dans AbView.
"""

from __future__ import annotations

import json
import logging
import unicodedata
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .comparaison import comparer
from .config import HORAIRES_PAR_DEFAUT, Config
from .exceptions import Derogation, charger_exceptions, exception_du_jour, fichier_exceptions_actif
from .exceptions import noms_inconnus as exceptions_inconnues
from .exceptions import purger as purger_exceptions
from .modeles import Changement, Creneau
from .synchro import etape, fenetre
from .vacances import Periode, charger_vacances, en_vacances, fichier_vacances_actif, noms_inconnus, purger

log = logging.getLogger("planning_relay")

JOURS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
TYPES = {"fixed", "shift", "allday"}


def charger(chemin: str | Path) -> list[dict]:
    regles = json.loads(Path(chemin).read_text(encoding="utf-8"))
    for p in regles:
        if not p.get("name") or p.get("type") not in TYPES:
            raise ValueError(f"Personne invalide dans {chemin} : {p.get('name')!r} ({p.get('type')!r})")
    return regles


def fichier_actif(cfg: Config) -> Path:
    """Le fichier modifié depuis le tableau de bord (volume) s'il existe, sinon celui de l'image.
    HORAIRES_FILE, quand il est donné, garde la priorité."""
    modifie = Path(cfg.dossier_config) / "horaires.json"
    if cfg.fichier_horaires == str(HORAIRES_PAR_DEFAUT) and modifie.is_file():
        return modifie
    return Path(cfg.fichier_horaires)


def cle(nom: str) -> str:
    """« Léa » → « horaires-lea » : propriété privée des événements de cette personne."""
    sans_accents = unicodedata.normalize("NFD", nom).encode("ascii", "ignore").decode()
    return "horaires-" + "-".join(sans_accents.lower().split())


def _position(personne: dict, jour: date, semaine: int) -> int:
    n = personne.get("cycleLength") or len(personne.get("rotation") or []) or 1
    if ancre := personne.get("cycleAnchor"):
        # Semaines réellement écoulées depuis la semaine de référence (lundi à lundi) :
        # « année × 52 + semaine » se trompe dès qu'une année ISO compte 53 semaines
        # (2026), et décale toute la rotation de l'année suivante.
        lundi_ancre = date.fromisocalendar(ancre["year"], ancre["week"], 1)
        ecart = ((jour - timedelta(days=jour.weekday())) - lundi_ancre).days // 7
        return (ancre["position"] + ecart) % n
    return (semaine + personne.get("offset", 0)) % n


def horaires_du_jour(personne: dict, jour: date) -> tuple[str, list[str]]:
    """(poste, ["HH:MM-HH:MM", ...]) ; poste vide pour des horaires fixes."""
    nom_jour = JOURS[jour.weekday()]
    if personne["type"] == "allday":
        if nom_jour not in personne.get("days", []):
            return "", []
        parite = jour.isocalendar().week % 2
        alterne = next((a["type"] for a in personne.get("alternating", []) if a["weekMod2"] == parite), "")
        return alterne, personne.get("hours") or ["journée"]
    if personne["type"] == "fixed":
        return "", personne.get("schedule", {}).get(nom_jour) or []

    semaine = jour.isocalendar().week
    rotation = personne.get("rotation") or []
    courant = (personne.get("weekOverrides") or {}).get(f"{jour.year}-{semaine}")
    if courant is None:
        position = _position(personne, jour, semaine)
        courant = rotation[position] if position < len(rotation) else None
    if not courant:
        return "", []
    exceptions = courant.get("exceptions") or {}
    heures = exceptions[nom_jour] if exceptions.get(nom_jour) is not None else courant.get("hours")
    return courant.get("shift", ""), heures or []


def creneaux(personne: dict, debut: date, fin: date) -> list[Creneau]:
    """Un créneau par jour travaillé entre deux dates incluses."""
    resultat = []
    jour = debut
    while jour <= fin:
        poste, heures = horaires_du_jour(personne, jour)
        if len(heures) > 1:
            raise ValueError(f"{personne['name']} : un seul créneau par jour ({jour}, {heures})")
        if heures == ["journée"]:
            resultat.append(Creneau(jour=jour, code=poste or personne["name"], poste=poste,
                                    categorie=personne.get("categorie")))
        elif heures:
            h_debut, h_fin = heures[0].split("-")
            resultat.append(Creneau(
                jour=jour,
                code=poste or (personne["name"] if personne["type"] == "allday" else "Travail"),
                debut=time.fromisoformat(h_debut),
                fin=time.fromisoformat(h_fin),
                poste=poste,
                categorie=personne.get("categorie"),
            ))
        jour += timedelta(days=1)
    return resultat


def avec_exceptions(lus: dict[date, Creneau], personne: dict, debut: date, fin: date,
                    derogations: list[Derogation], vacances: list[Periode] = ()) -> dict[date, Creneau]:
    """Remplace les heures des jours qui ont une exception (poste, code et catégorie conservés,
    sauf si l'exception donne un poste `shift` : poste et code deviennent ce poste, même un jour de repos).
    Un jour de vacances n'est jamais ressuscité par une exception."""
    resultat = dict(lus)
    jour = debut
    while jour <= fin:
        d = exception_du_jour(derogations, personne["name"], jour)
        if d and not en_vacances(vacances, personne["name"], jour):
            base = lus.get(jour)
            resultat[jour] = Creneau(
                jour=jour,
                code=d.poste or (base.code if base else "Travail"),
                debut=d.debut,
                fin=d.fin,
                poste=d.poste or (base.poste if base else ""),
                categorie=base.categorie if base else personne.get("categorie"),
            )
        jour += timedelta(days=1)
    return resultat


def passage_horaires(cfg: Config, personne: dict, agenda, aujourdhui: date,
                     vacances: list[Periode] = (), derogations: list[Derogation] = ()) -> list[Changement]:
    """Rend l'agenda identique aux horaires d'une personne, d'aujourd'hui à la fin de la fenêtre.
    Les jours de vacances de la personne ne produisent aucun créneau : l'événement
    déjà dans l'agenda pour ce jour devient un écart « suppr » et est retiré."""
    debut, fin = fenetre(aujourdhui, cfg.semaines)
    lus = {c.jour: c for c in creneaux(personne, debut, fin)
           if not en_vacances(vacances, personne["name"], c.jour)}
    lus = avec_exceptions(lus, personne, debut, fin, derogations, vacances)
    with etape("Google Agenda"):
        connus = agenda.lister(debut, fin)
        if not cfg.dry_run:
            agenda.ajouter_categories()
            agenda.rafraichir_titres()
    changements = comparer(connus, lus)
    log.info("%s : %d poste(s), %d changement(s)", cfg.personne, len(lus), len(changements))
    if cfg.dry_run:
        for ch in changements:
            log.info("[dry-run] %s %s %s", cfg.personne, ch.type, ch.jour)
        return changements
    with etape("Google Agenda"):
        agenda.appliquer(changements, aujourdhui, exact=True)
    return changements


def synchro_horaires(cfg: Config, service=None, aujourdhui: date | None = None) -> int:
    """Un passage pour toutes les personnes du fichier. Pas de mail : la santé du
    conteneur (compteur d'échecs) suffit à signaler une panne."""
    from .agenda import Agenda
    from .alerte import Compteur

    maintenant = datetime.now(ZoneInfo(cfg.fuseau))
    aujourdhui = aujourdhui or maintenant.date()
    compteur = Compteur(cfg.dossier_etat)
    try:
        personnes = charger(fichier_actif(cfg))
        # Vacances lues avant tout passage : mal formées, elles font échouer le
        # passage sans rien écrire, plutôt que recréer des horaires en vacances.
        chemin_vacances = fichier_vacances_actif(cfg)
        vacances = charger_vacances(chemin_vacances)
        if inconnus := noms_inconnus(vacances, [p["name"] for p in personnes]):
            log.warning("Vacances pour un nom inconnu de horaires.json : %s", ", ".join(inconnus))
        if not cfg.dry_run:
            vacances = purger(chemin_vacances, vacances, aujourdhui)
        # Même précaution pour les exceptions d'horaire : fichier mal formé = échec, rien d'écrit.
        chemin_exceptions = fichier_exceptions_actif(cfg)
        derogations = charger_exceptions(chemin_exceptions)
        if inconnus := exceptions_inconnues(derogations, [p["name"] for p in personnes]):
            log.warning("Exceptions pour un nom inconnu de horaires.json : %s", ", ".join(inconnus))
        if not cfg.dry_run:
            derogations = purger_exceptions(chemin_exceptions, derogations, aujourdhui)
        for personne in personnes:
            pcfg = replace(cfg, personne=personne["name"], cle_synchro=cle(personne["name"]),
                           couleur=personne.get("couleur", cfg.couleur) or None,
                           rappels=tuple(personne.get("rappels", ())))
            agenda = Agenda(pcfg, service=service)
            service = agenda.service  # une seule connexion pour tout le passage
            passage_horaires(pcfg, personne, agenda, aujourdhui, vacances=vacances, derogations=derogations)
        if cfg.url_kidsync or cfg.fichier_kidsync:
            # Les inscriptions des enfants (kidsync) dans le même passage, donc le même conteneur et le même
            # compteur de santé : une panne de l'une ou l'autre source est vue au même endroit.
            from .kidsync import passer_kidsync

            passer_kidsync(cfg, service, aujourdhui)
    except Exception as e:
        n = compteur.echec(maintenant)
        # Le type seul : le texte brut d'une erreur peut contenir des données.
        log.error("Passage en échec (%s : %s), %d échec(s) d'affilée",
                  getattr(e, "etape", "Horaires"), type(e).__name__, n)
        return 1
    compteur.succes()
    return 0
