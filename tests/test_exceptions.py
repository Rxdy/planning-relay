"""Exceptions d'horaire : exceptions.json décale les heures d'un jour pour une personne."""

import json
from dataclasses import replace
from datetime import date, time

import pytest

from planning_relay.agenda import PROP, Agenda
from planning_relay.config import HORAIRES_PAR_DEFAUT, Config
from planning_relay.exceptions import (
    Derogation, charger_exceptions, exception_du_jour, noms_inconnus, purger,
)
from planning_relay.horaires import charger, cle, passage_horaires, synchro_horaires
from planning_relay.vacances import Periode

from test_agenda import FauxService

REGLES = {p["name"]: p for p in charger(HORAIRES_PAR_DEFAUT)}
CFG = Config.depuis_env({"CONNECTOR": "horaires", "CALENDAR_ID": "affichage@group", "WEEKS": "2"})
LUNDI = date(2026, 12, 21)
DECALE = [Derogation("Caroline", LUNDI, time(12, 15), time(20, 15), "Décalé")]


def _agenda(nom: str, service=None) -> tuple[Config, Agenda]:
    pcfg = replace(CFG, personne=nom, cle_synchro=cle(nom))
    return pcfg, Agenda(pcfg, service=service or FauxService())


def _evenement(agenda, jour: str) -> dict:
    return next(e for e in agenda.service.events().stock.values() if e["start"]["dateTime"].startswith(jour))


def _ecrire(chemin, entrees):
    chemin.write_text(json.dumps(entrees), encoding="utf-8")
    return chemin


# --- Fichier et validation -------------------------------------------------------

def test_fichier_absent_aucune_exception(tmp_path):
    assert charger_exceptions(tmp_path / "exceptions.json") == []


def test_chargement_et_nom_insensible_aux_accents(tmp_path):
    f = _ecrire(tmp_path / "exceptions.json",
                [{"name": "Léa", "date": "2026-12-22", "hours": "10:00-15:00", "label": "RDV"}])
    exceptions = charger_exceptions(f)
    assert exception_du_jour(exceptions, "lea", date(2026, 12, 22)).heures == "10:00-15:00"
    assert exception_du_jour(exceptions, "Léa", date(2026, 12, 23)) is None   # un autre jour
    assert exception_du_jour(exceptions, "Rudy", date(2026, 12, 22)) is None  # une autre personne
    assert exception_du_jour(exceptions, "Léa", date(2027, 12, 22)) is None   # une autre année


@pytest.mark.parametrize("entree", [
    {"date": "2026-12-21", "hours": "12:15-20:15"},                            # name manquant
    {"name": "Caroline", "date": "21/12/2026", "hours": "12:15-20:15"},        # date illisible
    {"name": "Caroline", "date": "2026-12-21", "hours": "12h15-20h15"},        # format d'heures
    {"name": "Caroline", "date": "2026-12-21", "hours": "25:00-26:00"},        # heure impossible
    {"name": "Caroline", "date": "2026-12-21", "hours": "12:00-12:00"},        # début = fin
    {"name": "Caroline", "date": "2026-12-21"},                                # hours manquant
    {"name": "Caroline", "date": "2026-12-21", "hours": "12:15-20:15", "x": 1},  # clé inconnue
    {"name": "Caroline", "date": "2026-12-21", "hours": "12:15-20:15", "label": 3},
])
def test_entree_mal_formee_erreur_claire(tmp_path, entree):
    with pytest.raises(ValueError, match="Exceptions invalides"):
        charger_exceptions(_ecrire(tmp_path / "e.json", [entree]))


@pytest.mark.parametrize("contenu", ['{"name": "Caroline"}', "pas du json", '["texte"]'])
def test_fichier_mal_forme_erreur_claire(tmp_path, contenu):
    f = tmp_path / "e.json"
    f.write_text(contenu, encoding="utf-8")
    with pytest.raises(ValueError, match="Exceptions invalides"):
        charger_exceptions(f)


def test_deux_exceptions_le_meme_jour_refusees(tmp_path):
    e = {"name": "Caroline", "date": "2026-12-21", "hours": "12:15-20:15"}
    with pytest.raises(ValueError, match="même jour"):
        charger_exceptions(_ecrire(tmp_path / "e.json", [e, {**e, "hours": "10:00-18:00"}]))


def test_fichier_livre_avec_l_image_est_valide():
    from planning_relay.config import EXCEPTIONS_PAR_DEFAUT
    # Valide quel que soit le contenu : le fichier est vidé au fil du temps
    assert isinstance(charger_exceptions(EXCEPTIONS_PAR_DEFAUT), list)


def test_noms_inconnus_signales():
    assert noms_inconnus(DECALE, ["Caroline", "Léa"]) == []
    assert noms_inconnus([Derogation("Carolyne", LUNDI, time(9), time(17))], ["Caroline"]) == ["Carolyne"]


def test_purge_des_exceptions_passees_depuis_plus_de_30_jours(tmp_path):
    vieille = Derogation("Léa", date(2026, 8, 1), time(9), time(17))
    f = _ecrire(tmp_path / "e.json", [vieille.vers_json(), DECALE[0].vers_json()])
    restantes = purger(f, [vieille, DECALE[0]], date(2026, 12, 18))
    assert restantes == DECALE
    assert json.loads(f.read_text(encoding="utf-8")) == [DECALE[0].vers_json()]
    avant = f.read_text(encoding="utf-8")
    assert purger(f, restantes, date(2026, 12, 18)) == restantes
    assert f.read_text(encoding="utf-8") == avant


# --- Génération et agenda --------------------------------------------------------

def _heures(evenement) -> str:
    return evenement["start"]["dateTime"][11:16] + "-" + evenement["end"]["dateTime"][11:16]


def test_l_exception_remplace_les_heures_du_jour_et_garde_le_poste():
    # Semaine du 21/12 : Caroline est en Soir (13:00-21:00) ; le lundi passe à 12:15-20:15.
    cfg, agenda = _agenda("Caroline")
    passage_horaires(cfg, REGLES["Caroline"], agenda, LUNDI)
    normal = _evenement(agenda, "2026-12-21")
    assert _heures(normal) == "13:00-21:00"
    chs = passage_horaires(cfg, REGLES["Caroline"], agenda, LUNDI, derogations=DECALE)
    assert [ch.type for ch in chs] == ["modif"]
    decale = _evenement(agenda, "2026-12-21")
    assert _heures(decale) == "12:15-20:15"
    assert "Soir" in decale["summary"]
    assert _heures(_evenement(agenda, "2026-12-22")) == "13:00-21:00"  # les autres jours inchangés
    # Stable : un second passage ne change rien
    assert passage_horaires(cfg, REGLES["Caroline"], agenda, LUNDI, derogations=DECALE) == []


def test_seule_l_exception_du_jour_s_applique():
    cfg, agenda = _agenda("Caroline")
    voisines = [
        Derogation("Caroline", date(2026, 12, 20), time(9), time(17)),   # la veille : hors fenêtre, sans effet
        Derogation("Caroline", date(2026, 12, 22), time(10), time(18)),  # le lendemain : s'applique ce jour-là
    ]
    passage_horaires(cfg, REGLES["Caroline"], agenda, LUNDI, derogations=voisines)
    assert _heures(_evenement(agenda, "2026-12-21")) == "13:00-21:00"   # le 21 garde l'horaire habituel
    assert _heures(_evenement(agenda, "2026-12-22")) == "10:00-18:00"
    assert all(not e["start"]["dateTime"].startswith("2026-12-20") for e in agenda.service.events().stock.values())


def test_exception_un_jour_de_repos_cree_un_creneau_travail():
    cfg, agenda = _agenda("Rudy")  # horaires fixes lun-ven : le samedi est un repos
    samedi = [Derogation("Rudy", date(2026, 12, 26), time(10), time(14))]
    passage_horaires(cfg, REGLES["Rudy"], agenda, LUNDI, derogations=samedi)
    assert _heures(_evenement(agenda, "2026-12-26")) == "10:00-14:00"


def test_exception_de_nuit_passant_minuit():
    cfg, agenda = _agenda("Caroline")
    nuit = [Derogation("Caroline", LUNDI, time(22), time(6))]
    passage_horaires(cfg, REGLES["Caroline"], agenda, LUNDI, derogations=nuit)
    e = _evenement(agenda, "2026-12-21")
    assert e["start"]["dateTime"][:16] == "2026-12-21T22:00"
    assert e["end"]["dateTime"][:16] == "2026-12-22T06:00"


def test_les_vacances_restent_prioritaires_sur_une_exception():
    cfg, agenda = _agenda("Caroline")
    vacances = [Periode("Caroline", LUNDI, LUNDI)]
    passage_horaires(cfg, REGLES["Caroline"], agenda, LUNDI, vacances=vacances, derogations=DECALE)
    assert all(not e["start"]["dateTime"].startswith("2026-12-21")
               for e in agenda.service.events().stock.values())


def test_l_exception_d_une_personne_ne_touche_pas_les_autres():
    cfg, agenda = _agenda("Luis")
    passage_horaires(cfg, REGLES["Luis"], agenda, LUNDI, derogations=DECALE)
    assert all("12:15" not in _heures(e) for e in agenda.service.events().stock.values())


def test_shift_change_le_poste_et_les_heures_du_jour():
    # Semaine du 21/12 : Caroline est en Soir ; le lundi devient un Matin 05:00-13:00.
    cfg, agenda = _agenda("Caroline")
    passage_horaires(cfg, REGLES["Caroline"], agenda, LUNDI)
    matin = [Derogation("Caroline", LUNDI, time(5), time(13), poste="Matin")]
    chs = passage_horaires(cfg, REGLES["Caroline"], agenda, LUNDI, derogations=matin)
    assert [ch.type for ch in chs] == ["modif"]
    e = _evenement(agenda, "2026-12-21")
    assert _heures(e) == "05:00-13:00" and "Matin" in e["summary"] and "Soir" not in e["summary"]
    assert "Soir" in _evenement(agenda, "2026-12-22")["summary"]  # les autres jours inchangés
    assert passage_horaires(cfg, REGLES["Caroline"], agenda, LUNDI, derogations=matin) == []


def test_shift_a_heures_egales_change_quand_meme_l_agenda():
    # Même horaires, autre poste : le changement doit atteindre l'agenda.
    cfg, agenda = _agenda("Caroline")
    passage_horaires(cfg, REGLES["Caroline"], agenda, LUNDI)
    nuit = [Derogation("Caroline", LUNDI, time(13), time(21), poste="Nuit")]
    chs = passage_horaires(cfg, REGLES["Caroline"], agenda, LUNDI, derogations=nuit)
    assert [ch.type for ch in chs] == ["modif"]
    assert "Nuit" in _evenement(agenda, "2026-12-21")["summary"]


def test_shift_un_jour_de_repos_cree_un_creneau_de_ce_poste():
    cfg, agenda = _agenda("Rudy")
    samedi = [Derogation("Rudy", date(2026, 12, 26), time(10), time(14), poste="Garde")]
    passage_horaires(cfg, REGLES["Rudy"], agenda, LUNDI, derogations=samedi)
    assert "Garde" in _evenement(agenda, "2026-12-26")["summary"]


def test_shift_lu_ecrit_et_valide(tmp_path):
    entree = {"name": "Lea", "date": "2026-12-22", "hours": "10:00-15:00", "shift": " Matin "}
    d = charger_exceptions(_ecrire(tmp_path / "e.json", [entree]))[0]
    assert d.poste == "Matin" and d.vers_json()["shift"] == "Matin"
    assert "shift" not in Derogation("Lea", LUNDI, time(10), time(15)).vers_json()
    with pytest.raises(ValueError, match="shift doit être un texte"):
        charger_exceptions(_ecrire(tmp_path / "f.json", [{**entree, "shift": 3}]))


def test_synchro_lit_exceptions_du_volume_et_les_purge(tmp_path):
    vieille = Derogation("Léa", date(2026, 8, 1), time(9), time(17))
    _ecrire(tmp_path / "exceptions.json", [vieille.vers_json(), DECALE[0].vers_json()])
    service = FauxService()
    cfg = replace(CFG, dossier_etat=str(tmp_path), dossier_config=str(tmp_path))
    assert synchro_horaires(cfg, service=service, aujourdhui=LUNDI) == 0
    caroline = [e for e in service.events().stock.values()
                if e["extendedProperties"]["private"][PROP] == "horaires-caroline"]
    assert any(_heures(e) == "12:15-20:15" and e["start"]["dateTime"].startswith("2026-12-21") for e in caroline)
    assert json.loads((tmp_path / "exceptions.json").read_text(encoding="utf-8")) == [DECALE[0].vers_json()]


def test_synchro_exceptions_mal_formees_compte_un_echec_sans_rien_ecrire(tmp_path):
    _ecrire(tmp_path / "exceptions.json", [{"name": "Caroline", "date": "x", "hours": "y"}])
    service = FauxService()
    cfg = replace(CFG, dossier_etat=str(tmp_path), dossier_config=str(tmp_path))
    assert synchro_horaires(cfg, service=service, aujourdhui=LUNDI) == 1
    assert service.events().stock == {}
