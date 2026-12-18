"""Vacances : vacances.json filtre la génération et retire les événements déjà créés."""

import json
from dataclasses import replace
from datetime import date

import pytest

from planning_relay.agenda import PROP, Agenda
from planning_relay.config import HORAIRES_PAR_DEFAUT, Config
from planning_relay.horaires import charger, cle, passage_horaires, synchro_horaires
from planning_relay.vacances import Periode, charger_vacances, en_vacances, noms_inconnus, purger

from test_agenda import FauxService

REGLES = {p["name"]: p for p in charger(HORAIRES_PAR_DEFAUT)}
CFG = Config.depuis_env({"CONNECTOR": "horaires", "CALENDAR_ID": "affichage@group", "WEEKS": "2"})
# Semaine de Noël 2026 : Rudy en vacances du lundi 21 au dimanche 27 décembre.
NOEL = date(2026, 12, 21)
VACANCES_RUDY = [Periode("Rudy", date(2026, 12, 21), date(2026, 12, 27), "Vacances de Noël")]


def _agenda(nom: str, service=None) -> tuple[Config, Agenda]:
    pcfg = replace(CFG, personne=nom, cle_synchro=cle(nom))
    return pcfg, Agenda(pcfg, service=service or FauxService())


def _jours(agenda) -> list[str]:
    return sorted(e["start"]["dateTime"][:10] for e in agenda.service.events().stock.values())


# --- Fichier et validation -------------------------------------------------------

def test_fichier_absent_aucune_vacances(tmp_path):
    assert charger_vacances(tmp_path / "vacances.json") == []


def test_chargement_et_bornes_incluses(tmp_path):
    f = tmp_path / "vacances.json"
    f.write_text(json.dumps([{"name": "Rudy", "from": "2026-12-21", "to": "2026-12-27",
                              "label": "Vacances de Noël"}]), encoding="utf-8")
    periodes = charger_vacances(f)
    assert en_vacances(periodes, "Rudy", date(2026, 12, 21))
    assert en_vacances(periodes, "Rudy", date(2026, 12, 27))
    assert not en_vacances(periodes, "Rudy", date(2026, 12, 28))
    # Dates complètes : aucun impact sur l'année suivante ni sur les autres
    assert not en_vacances(periodes, "Rudy", date(2027, 12, 25))
    assert not en_vacances(periodes, "Léa", date(2026, 12, 25))
    # Nom insensible à la casse et aux accents
    assert en_vacances([Periode("Léa", date(2026, 8, 1), date(2026, 8, 15))], "lea", date(2026, 8, 10))


@pytest.mark.parametrize("contenu", [
    '[{"name": "Rudy", "from": "2026-12-27", "to": "2026-12-21"}]',          # to avant from
    '[{"from": "2026-12-21", "to": "2026-12-27"}]',                           # name manquant
    '[{"name": "Rudy", "from": "21/12/2026", "to": "2026-12-27"}]',           # date illisible
    '[{"name": "Rudy", "from": "2026-12-21", "to": "2026-12-27", "x": 1}]',   # clé inconnue
    '{"name": "Rudy"}',                                                       # pas une liste
    "pas du json",
])
def test_fichier_mal_forme_erreur_claire(tmp_path, contenu):
    f = tmp_path / "vacances.json"
    f.write_text(contenu, encoding="utf-8")
    with pytest.raises(ValueError, match="Vacances invalides"):
        charger_vacances(f)


def test_noms_inconnus_signales():
    assert noms_inconnus(VACANCES_RUDY, ["Rudy", "Léa"]) == []
    assert noms_inconnus([Periode("Rudi", NOEL, NOEL)], ["Rudy"]) == ["Rudi"]


def test_purge_des_periodes_terminees_depuis_plus_de_30_jours(tmp_path):
    f = tmp_path / "vacances.json"
    periodes = [Periode("Léa", date(2026, 8, 1), date(2026, 8, 15)),
                Periode("Rudy", date(2026, 12, 21), date(2026, 12, 27), "Vacances de Noël")]
    f.write_text(json.dumps([p.vers_json() for p in periodes]), encoding="utf-8")
    restantes = purger(f, periodes, date(2026, 12, 18))
    assert [p.nom for p in restantes] == ["Rudy"]
    assert json.loads(f.read_text(encoding="utf-8")) == [periodes[1].vers_json()]
    # Rien à purger : fichier inchangé
    avant = f.read_text(encoding="utf-8")
    assert purger(f, restantes, date(2026, 12, 18)) == restantes
    assert f.read_text(encoding="utf-8") == avant


# --- Génération et agenda --------------------------------------------------------

def test_aucun_horaire_pendant_les_vacances():
    cfg, agenda = _agenda("Rudy")
    passage_horaires(cfg, REGLES["Rudy"], agenda, NOEL, vacances=VACANCES_RUDY)
    # Fenêtre 2 semaines depuis le 21/12 : seule la semaine du 28/12 est publiée
    assert _jours(agenda) == ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01"]


def test_evenements_existants_supprimes_quand_les_vacances_arrivent():
    cfg, agenda = _agenda("Rudy")
    passage_horaires(cfg, REGLES["Rudy"], agenda, NOEL)  # sans vacances : semaine publiée
    assert "2026-12-25" in _jours(agenda)
    chs = passage_horaires(cfg, REGLES["Rudy"], agenda, NOEL, vacances=VACANCES_RUDY)
    assert sorted(ch.type for ch in chs) == ["suppr"] * 5
    assert _jours(agenda) == ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01"]
    # Second passage : plus rien à changer, pas de recréation
    assert passage_horaires(cfg, REGLES["Rudy"], agenda, NOEL, vacances=VACANCES_RUDY) == []


def test_vacances_d_une_personne_ne_touchent_pas_les_autres():
    cfg, agenda = _agenda("Léa")
    passage_horaires(cfg, REGLES["Léa"], agenda, NOEL, vacances=VACANCES_RUDY)
    assert "2026-12-25" in _jours(agenda)


def test_synchro_lit_vacances_du_volume(tmp_path):
    (tmp_path / "vacances.json").write_text(
        json.dumps([p.vers_json() for p in VACANCES_RUDY]), encoding="utf-8")
    service = FauxService()
    cfg = replace(CFG, dossier_etat=str(tmp_path), dossier_config=str(tmp_path))
    assert synchro_horaires(cfg, service=service, aujourdhui=NOEL) == 0
    rudy = [e for e in service.events().stock.values()
            if e["extendedProperties"]["private"][PROP] == "horaires-rudy"]
    assert all(not e["start"]["dateTime"].startswith("2026-12-2") or
               e["start"]["dateTime"][:10] >= "2026-12-28" for e in rudy)
    assert rudy  # la semaine du 28/12 reste publiée


def test_synchro_vacances_mal_formees_compte_un_echec_sans_rien_ecrire(tmp_path):
    (tmp_path / "vacances.json").write_text('[{"name": "Rudy", "from": "x", "to": "y"}]', encoding="utf-8")
    service = FauxService()
    cfg = replace(CFG, dossier_etat=str(tmp_path), dossier_config=str(tmp_path))
    assert synchro_horaires(cfg, service=service, aujourdhui=NOEL) == 1
    assert service.events().stock == {}
