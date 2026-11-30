import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from planning_relay.alerte import Compteur
from planning_relay.config import Config
from planning_relay.service import prochaine_heure, sante, tourner

PARIS = ZoneInfo("Europe/Paris")


def cfg(tmp_path):
    return Config.depuis_env({"STATE_DIR": str(tmp_path)})


def t(h, m=0, s=0, jour=5):
    return datetime(2026, 10, jour, h, m, s, tzinfo=PARIS)


def test_prochaine_heure_pile():
    assert prochaine_heure(t(15, 26, 40)) == t(16)
    assert prochaine_heure(t(16)) == t(17)  # pile à l'heure : la suivante
    assert prochaine_heure(t(23, 59, 59)) == t(0, jour=6)


class Horloge:
    """Avance le temps à chaque attente au lieu de dormir."""

    def __init__(self, depart):
        self.maintenant = depart

    def __call__(self):
        return self.maintenant


class Arret(threading.Event):
    def __init__(self, horloge, passages_max, passages):
        super().__init__()
        self.horloge, self.max, self.passages = horloge, passages_max, passages

    def wait(self, timeout=None):
        self.horloge.maintenant += timedelta(seconds=timeout)
        return self.is_set()


def test_un_passage_a_chaque_heure_pile_jamais_au_demarrage(tmp_path):
    horloge = Horloge(t(15, 26, 40))
    heures = []
    arret = Arret(horloge, 3, heures)

    def passage(_cfg):
        heures.append(horloge().strftime("%H:%M:%S"))
        if len(heures) == 3:
            arret.set()

    tourner(cfg(tmp_path), passage, arret, horloge)
    assert heures == ["16:00:00", "17:00:00", "18:00:00"]
    assert (tmp_path / "dernier_passage").read_text().startswith("2026-10-05T18:00")


def test_arret_pendant_l_attente_sans_passage(tmp_path):
    horloge = Horloge(t(15, 26))
    arret = Arret(horloge, 0, [])
    arret.set()
    appels = []
    tourner(cfg(tmp_path), lambda c: appels.append(1), arret, horloge)
    assert appels == []


def test_une_erreur_n_arrete_pas_le_service(tmp_path):
    horloge = Horloge(t(15, 59))
    n = []
    arret = Arret(horloge, 2, n)

    def passage(_cfg):
        n.append(1)
        if len(n) == 2:
            arret.set()
        raise RuntimeError("imprévu")

    tourner(cfg(tmp_path), passage, arret, horloge)
    assert len(n) == 2


def test_sante(tmp_path):
    c = cfg(tmp_path)
    assert sante(c, t(15))[0]  # juste démarré, aucun passage encore
    (tmp_path / "dernier_passage").write_text(t(15).isoformat())
    assert sante(c, t(16, 30))[0]
    assert not sante(c, t(17, 31))[0]  # plus de 2 h 30 sans passage : bloqué
    compteur = Compteur(str(tmp_path))
    for _ in range(3):
        compteur.echec()
    ok, message = sante(c, t(15, 10))
    assert not ok and "3 échecs" in message
    compteur.succes()
    assert sante(c, t(15, 10))[0]


def test_sante_avec_horaires_dans_le_meme_conteneur(tmp_path):
    from dataclasses import replace

    from planning_relay.alerte import SEUIL

    c = replace(cfg(tmp_path), horaires_aussi=True)
    assert sante(c, t(15))[0]
    h = Compteur(str(tmp_path / "horaires"))
    for _ in range(SEUIL):
        h.echec(t(15))
    ok, message = sante(c, t(15, 10))
    assert not ok and "horaires" in message
    # sans le partage, ce compteur n'est pas regardé
    assert sante(replace(c, horaires_aussi=False), t(15, 10))[0]


def test_config_du_passage_horaires_partage(tmp_path):
    from dataclasses import replace

    from planning_relay.__main__ import cfg_horaires

    c = replace(cfg(tmp_path), connecteur="silae", horaires_aussi=True, horaires_semaines=2, horaires_couleur="7")
    ch = cfg_horaires(c)
    assert (ch.connecteur, ch.semaines, ch.couleur) == ("horaires", 2, "7")
    assert ch.dossier_etat == str(tmp_path / "horaires") and not ch.horaires_aussi


def test_silae_desactive_ne_fait_que_les_horaires(tmp_path, monkeypatch):
    from dataclasses import replace
    from planning_relay import __main__ as m
    from planning_relay import horaires

    appels = []
    monkeypatch.setattr(horaires, "synchro_horaires", lambda c: appels.append(c.connecteur) or 0)
    c = replace(cfg(tmp_path), connecteur="silae", horaires_aussi=True, silae_actif=False)
    assert m.synchro(c) == 0
    assert appels == ["horaires"]  # pas de second passage : Silae n'est pas interrogé


def test_silae_actif_par_defaut_et_desactivable_par_env():
    from planning_relay.config import Config

    assert Config.depuis_env({}).silae_actif
    assert not Config.depuis_env({"SILAE_ACTIF": "0"}).silae_actif
