"""Exceptions d'horaire (donnees/exceptions.json) : un jour donné, une personne travaille à d'autres heures.

horaires.json dit le quotidien, vacances.json dit les absences ; exceptions.json
dit les horaires décalés ponctuels, une entrée par personne et par jour :

    [{"name": "Caroline", "date": "2026-12-21", "hours": "12:15-20:15",
      "label": "Décalé"}]

L'exception remplace l'horaire généré ce jour-là, et seulement ce jour-là. Par
défaut le poste (Soir, Nuit…) reste celui du planning et seules les heures
changent ; la clé facultative `shift` le remplace aussi ("shift": "Soir" : le
jour devient un poste Soir). Sans poste ce jour-là (jour de repos) et sans
`shift`, l'exception crée un créneau « Travail »; avec `shift`, un créneau de ce poste.
Les vacances restent prioritaires : une exception un jour de vacances est sans
effet. Comme l'agenda est la copie exacte du fichier, une correction faite à la
main dans Google Agenda n'est conservée que si elle est écrite ici.

Même logique de fichier que vacances.json : celui du volume
(/data/exceptions.json, éditable sans rebuild) est préféré à celui de l'image ;
EXCEPTIONS_FILE, quand il est donné, garde la priorité. Fichier absent : aucune
exception. Fichier mal formé : erreur claire et passage en échec, plutôt que
réécrire l'horaire habituel par-dessus une exception.

Les exceptions passées depuis plus de 30 jours sont purgées du fichier actif
quand il est inscriptible ; celui de l'image n'est jamais réécrit.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date, time, timedelta
from pathlib import Path

from .vacances import _normaliser

log = logging.getLogger("planning_relay")

CLES = {"name", "date", "hours", "label", "shift"}
RETENTION_JOURS = 30
_HEURES = re.compile(r"^(\d{2}:\d{2})-(\d{2}:\d{2})$")


@dataclass(frozen=True)
class Derogation:
    nom: str
    jour: date
    debut: time
    fin: time
    libelle: str = ""
    poste: str = ""  # remplace le poste du planning ; vide : le poste du planning reste

    @property
    def heures(self) -> str:
        return f"{self.debut:%H:%M}-{self.fin:%H:%M}"

    def vers_json(self) -> dict:
        entree = {"name": self.nom, "date": self.jour.isoformat(), "hours": self.heures}
        if self.libelle:
            entree["label"] = self.libelle
        if self.poste:
            entree["shift"] = self.poste
        return entree


def _invalide(chemin, detail: str, index: int | None = None, nom: str = "") -> ValueError:
    lieu = f", entrée {index}" if index is not None else ""
    qui = f" ({nom})" if nom else ""
    return ValueError(f"Exceptions invalides dans {chemin}{lieu}{qui} : {detail}")


def charger_exceptions(chemin: str | Path) -> list[Derogation]:
    """Lit et valide exceptions.json. Fichier absent : aucune exception."""
    chemin = Path(chemin)
    if not chemin.is_file():
        return []
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise _invalide(chemin, f"JSON illisible ({e})") from None
    if not isinstance(brut, list):
        raise _invalide(chemin, "une liste d'entrées est attendue")
    resultat, vues = [], set()
    for i, entree in enumerate(brut):
        if not isinstance(entree, dict):
            raise _invalide(chemin, "un objet est attendu", i)
        if inconnues := set(entree) - CLES:
            raise _invalide(chemin, f"clé(s) inconnue(s) {sorted(inconnues)} (attendues : name, date, hours, label, shift)", i)
        nom = entree.get("name")
        if not isinstance(nom, str) or not nom.strip():
            raise _invalide(chemin, "name manquant ou vide", i)
        nom = nom.strip()
        try:
            jour = date.fromisoformat(entree.get("date"))
        except (TypeError, ValueError):
            raise _invalide(chemin, f"date={entree.get('date')!r} n'est pas une date AAAA-MM-JJ", i, nom) from None
        trouve = _HEURES.match(entree.get("hours") or "") if isinstance(entree.get("hours"), str) else None
        if not trouve:
            raise _invalide(chemin, f"hours={entree.get('hours')!r} n'est pas au format HH:MM-HH:MM", i, nom)
        try:
            debut, fin = time.fromisoformat(trouve[1]), time.fromisoformat(trouve[2])
        except ValueError:
            raise _invalide(chemin, f"hours={entree['hours']!r} contient une heure impossible", i, nom) from None
        if debut == fin:
            raise _invalide(chemin, f"hours={entree['hours']!r} : début et fin identiques", i, nom)
        libelle = entree.get("label", "")
        if not isinstance(libelle, str):
            raise _invalide(chemin, "label doit être un texte", i, nom)
        poste = entree.get("shift", "")
        if not isinstance(poste, str):
            raise _invalide(chemin, "shift doit être un texte (le nom du poste)", i, nom)
        cle = (_normaliser(nom), jour)
        if cle in vues:
            raise _invalide(chemin, f"deux exceptions pour le même jour ({jour})", i, nom)
        vues.add(cle)
        resultat.append(Derogation(nom=nom, jour=jour, debut=debut, fin=fin, libelle=libelle.strip(), poste=poste.strip()))
    return resultat


def fichier_exceptions_actif(cfg) -> Path:
    """Le fichier du volume s'il existe, sinon celui de l'image.
    EXCEPTIONS_FILE, quand il est donné, garde la priorité."""
    from .config import EXCEPTIONS_PAR_DEFAUT

    if cfg.fichier_exceptions and cfg.fichier_exceptions != str(EXCEPTIONS_PAR_DEFAUT):
        return Path(cfg.fichier_exceptions)
    modifie = Path(cfg.dossier_config) / "exceptions.json"
    if modifie.is_file():
        return modifie
    return EXCEPTIONS_PAR_DEFAUT


def exception_du_jour(exceptions: list[Derogation], nom: str, jour: date) -> Derogation | None:
    cible = _normaliser(nom)
    return next((e for e in exceptions if e.jour == jour and _normaliser(e.nom) == cible), None)


def noms_inconnus(exceptions: list[Derogation], noms_connus) -> list[str]:
    """Noms d'exceptions sans personne correspondante dans horaires.json (faute de frappe ?)."""
    connus = {_normaliser(n) for n in noms_connus}
    return sorted({e.nom for e in exceptions if _normaliser(e.nom) not in connus})


def purger(chemin: str | Path, exceptions: list[Derogation], aujourdhui: date,
           retention_jours: int = RETENTION_JOURS) -> list[Derogation]:
    """Retire les exceptions passées depuis plus de `retention_jours` jours.

    Réécrit le fichier (atomiquement) seulement s'il change et s'il est
    inscriptible ; sinon journalise et rend les exceptions restantes sans
    échouer le passage.
    """
    limite = aujourdhui - timedelta(days=retention_jours)
    restantes = [e for e in exceptions if e.jour >= limite]
    if len(restantes) == len(exceptions):
        return restantes
    chemin = Path(chemin)
    try:
        temporaire = chemin.with_suffix(".json.tmp")
        temporaire.write_text(
            json.dumps([e.vers_json() for e in restantes], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporaire.replace(chemin)
        log.info("Exceptions : %d expirée(s) purgée(s) de %s", len(exceptions) - len(restantes), chemin)
    except OSError as e:
        log.warning("Exceptions : purge non écrite dans %s (%s), exceptions expirées ignorées",
                    chemin, type(e).__name__)
    return restantes
