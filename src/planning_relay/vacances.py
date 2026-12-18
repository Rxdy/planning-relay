"""Vacances (donnees/vacances.json) : les périodes où une personne ne travaille pas.

horaires.json dit le quotidien (postes fixes, rotations) ; vacances.json dit les
exceptions datées, pour tout le monde, une entrée par période :

    [{"name": "Rudy", "from": "2026-12-21", "to": "2026-12-27",
      "label": "Vacances de Noël"}]

Dates complètes, avec l'année, bornes incluses : une entrée 2026 ne touche
jamais 2027, ni les autres personnes. Pendant la génération, un jour de
vacances ne produit aucun créneau ; comme l'agenda est la copie exacte du
fichier (comparaison), l'événement déjà créé pour ce jour est supprimé au
passage suivant.

Même logique de préférence que horaires.json : le fichier du volume
(/data/vacances.json, éditable sans rebuild) est préféré à celui de l'image ;
VACANCES_FILE, quand il est donné, garde la priorité. Fichier absent : aucune
vacances, comportement d'avant. Fichier mal formé : erreur claire et passage
en échec, plutôt que recréer des horaires pendant des vacances.

Les périodes terminées depuis plus de 30 jours sont purgées du fichier actif
quand il est inscriptible (celui du volume) : le fichier reste court. Celui
de l'image, en lecture seule, n'est jamais réécrit ; ses entrées expirées
sont simplement sans effet.
"""

from __future__ import annotations

import json
import logging
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

log = logging.getLogger("planning_relay")

CLES = {"name", "from", "to", "label"}
RETENTION_JOURS = 30


@dataclass(frozen=True)
class Periode:
    nom: str
    debut: date
    fin: date
    libelle: str = ""

    def couvre(self, jour: date) -> bool:
        return self.debut <= jour <= self.fin

    def vers_json(self) -> dict:
        entree = {"name": self.nom, "from": self.debut.isoformat(), "to": self.fin.isoformat()}
        if self.libelle:
            entree["label"] = self.libelle
        return entree


def _normaliser(nom: str) -> str:
    """« Léa » et « lea » désignent la même personne."""
    sans_accents = unicodedata.normalize("NFD", nom).encode("ascii", "ignore").decode()
    return " ".join(sans_accents.lower().split())


def _date(valeur, chemin, index: int, champ: str) -> date:
    try:
        return date.fromisoformat(valeur)
    except (TypeError, ValueError):
        raise ValueError(
            f"Vacances invalides dans {chemin}, entrée {index} : "
            f"{champ}={valeur!r} n'est pas une date AAAA-MM-JJ"
        ) from None


def charger_vacances(chemin: str | Path) -> list[Periode]:
    """Lit et valide vacances.json. Fichier absent : aucune période."""
    chemin = Path(chemin)
    if not chemin.is_file():
        return []
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"Vacances invalides dans {chemin} : JSON illisible ({e})") from None
    if not isinstance(brut, list):
        raise ValueError(f"Vacances invalides dans {chemin} : une liste d'entrées est attendue")
    periodes = []
    for i, entree in enumerate(brut):
        if not isinstance(entree, dict):
            raise ValueError(f"Vacances invalides dans {chemin}, entrée {i} : un objet est attendu")
        inconnues = set(entree) - CLES
        if inconnues:
            raise ValueError(
                f"Vacances invalides dans {chemin}, entrée {i} : "
                f"clé(s) inconnue(s) {sorted(inconnues)} (attendues : name, from, to, label)"
            )
        nom = entree.get("name")
        if not isinstance(nom, str) or not nom.strip():
            raise ValueError(f"Vacances invalides dans {chemin}, entrée {i} : name manquant ou vide")
        debut = _date(entree.get("from"), chemin, i, "from")
        fin = _date(entree.get("to"), chemin, i, "to")
        if fin < debut:
            raise ValueError(
                f"Vacances invalides dans {chemin}, entrée {i} ({nom}) : "
                f"to ({fin}) est avant from ({debut})"
            )
        libelle = entree.get("label", "")
        if not isinstance(libelle, str):
            raise ValueError(f"Vacances invalides dans {chemin}, entrée {i} ({nom}) : label doit être un texte")
        periodes.append(Periode(nom=nom.strip(), debut=debut, fin=fin, libelle=libelle.strip()))
    return periodes


def fichier_vacances_actif(cfg) -> Path:
    """Le fichier du volume s'il existe, sinon celui de l'image.
    VACANCES_FILE, quand il est donné, garde la priorité."""
    from .config import VACANCES_PAR_DEFAUT

    if cfg.fichier_vacances and cfg.fichier_vacances != str(VACANCES_PAR_DEFAUT):
        return Path(cfg.fichier_vacances)
    modifie = Path(cfg.dossier_config) / "vacances.json"
    if modifie.is_file():
        return modifie
    return VACANCES_PAR_DEFAUT


def en_vacances(periodes: list[Periode], nom: str, jour: date) -> bool:
    cible = _normaliser(nom)
    return any(_normaliser(p.nom) == cible and p.couvre(jour) for p in periodes)


def noms_inconnus(periodes: list[Periode], noms_connus) -> list[str]:
    """Noms de vacances sans personne correspondante dans horaires.json (faute de frappe ?)."""
    connus = {_normaliser(n) for n in noms_connus}
    return sorted({p.nom for p in periodes if _normaliser(p.nom) not in connus})


def purger(chemin: str | Path, periodes: list[Periode], aujourdhui: date,
           retention_jours: int = RETENTION_JOURS) -> list[Periode]:
    """Retire les périodes terminées depuis plus de `retention_jours` jours.

    Réécrit le fichier (atomiquement) seulement s'il change et s'il est
    inscriptible ; sinon, journalise et rend les périodes restantes sans
    échouer le passage. Rend toujours la liste purgée, à utiliser telle quelle.
    """
    limite = aujourdhui - timedelta(days=retention_jours)
    restantes = [p for p in periodes if p.fin >= limite]
    if len(restantes) == len(periodes):
        return restantes
    chemin = Path(chemin)
    try:
        temporaire = chemin.with_suffix(".json.tmp")
        temporaire.write_text(
            json.dumps([p.vers_json() for p in restantes], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporaire.replace(chemin)
        log.info("Vacances : %d période(s) expirée(s) purgée(s) de %s",
                 len(periodes) - len(restantes), chemin)
    except OSError as e:
        log.warning("Vacances : purge non écrite dans %s (%s), périodes expirées ignorées",
                    chemin, type(e).__name__)
    return restantes
