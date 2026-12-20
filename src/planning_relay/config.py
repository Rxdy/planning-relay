from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Horaires en dur livrés avec l'image (CONNECTOR=horaires)
HORAIRES_PAR_DEFAUT = Path(__file__).parent / "donnees" / "horaires.json"
# Vacances livrées avec l'image ; /data/vacances.json (volume) est préféré, voir vacances.py
VACANCES_PAR_DEFAUT = Path(__file__).parent / "donnees" / "vacances.json"
# Exceptions d'horaire livrées avec l'image ; /data/exceptions.json (volume) est préféré, voir exceptions.py
EXCEPTIONS_PAR_DEFAUT = Path(__file__).parent / "donnees" / "exceptions.json"


def _liste(valeur: str) -> list[str]:
    return [v.strip() for v in valeur.split(",") if v.strip()]


@dataclass(frozen=True)
class Config:
    # Plateforme
    connecteur: str
    platform_user: str
    platform_password: str
    person_match: str
    fichier_planning: str
    fichier_horaires: str
    # Personne suivie
    personne: str
    cle_synchro: str
    # Google Agenda
    google_sa_json: str
    calendar_id: str
    titre: str
    couleur: str | None
    # Notifications Google Agenda, en minutes avant le début ; aucune par défaut
    # (les postes sont quotidiens). Fixées par personne dans les horaires en dur.
    rappels: tuple[int, ...] = ()
    codes_ignores: list[str] = field(default_factory=list)
    # Mail
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    # Adresse d'expéditeur affichée ; par défaut, l'identifiant de connexion (SMTP_USER)
    smtp_from: str = ""
    mail_to: list[str] = field(default_factory=list)
    alerte_to: list[str] = field(default_factory=list)
    # Exécution
    semaines: int = 8
    essais: int = 3
    delai_essai: int = 300
    fuseau: str = "Europe/Paris"
    dry_run: bool = False
    dossier_etat: str = "/data"
    # Racine du volume (STATE_DIR) : le tableau de bord y écrit horaires.json, que les passages préfèrent
    # au fichier livré avec l'image. Reste fixe quand dossier_etat descend dans horaires/.
    dossier_config: str = "/data"
    # Le même conteneur fait aussi le passage « horaires » (HORAIRES_AUSSI=1), avec son propre
    # dossier d'état (sous-dossier horaires/), sa fenêtre et sa couleur
    horaires_aussi: bool = False
    # SILAE_ACTIF=0 : le conteneur ne va plus lire Silae (plus de planning à suivre) et ne fait que le passage horaires
    silae_actif: bool = True
    horaires_semaines: int = 2
    horaires_couleur: str | None = None
    # Inscriptions des enfants (CONNECTOR=kidsync) : fichier écrit par kidsync
    fichier_kidsync: str = ""
    # ou le serveur de kidsync (le conteneur va chercher le fichier) : KIDSYNC_URL + KIDSYNC_TOKEN
    url_kidsync: str = ""
    jeton_kidsync: str = ""
    # Les enfants suivis, même absents du fichier : leurs anciennes cartes sont retirées de l'agenda
    enfants_kidsync: tuple[str, ...] = ("lyam", "noah")
    # Vacances (vacances.json) : VACANCES_FILE force un fichier, sinon /data puis l'image
    fichier_vacances: str = ""
    # Exceptions d'horaire (exceptions.json) : EXCEPTIONS_FILE force un fichier, sinon /data puis l'image
    fichier_exceptions: str = ""

    @classmethod
    def depuis_env(cls, env: dict[str, str] | None = None) -> Config:
        env = os.environ if env is None else env
        g = lambda k, d="": env.get(k, d).strip()  # noqa: E731
        return cls(
            connecteur=g("CONNECTOR", "silae"),
            platform_user=g("PLATFORM_USER"),
            platform_password=g("PLATFORM_PASSWORD"),
            person_match=g("PERSON_MATCH"),
            fichier_planning=g("PLANNING_FILE"),
            fichier_horaires=g("HORAIRES_FILE") or str(HORAIRES_PAR_DEFAUT),
            personne=g("PERSON_NAME", "Charlène"),
            cle_synchro=g("SYNC_KEY", "charlene"),
            google_sa_json=g("GOOGLE_SA_JSON"),
            calendar_id=g("CALENDAR_ID"),
            titre=g("EVENT_TITLE", "{personne} — {poste}"),
            couleur=g("EVENT_COLOR_ID") or None,
            # Repos et récup férié ne vont pas dans l'agenda : un jour vide est un repos.
            codes_ignores=[c.upper() for c in _liste(g("SKIP_CODES") or "R,RF")],
            smtp_host=g("SMTP_HOST", "smtp.gmail.com"),
            smtp_port=int(g("SMTP_PORT", "465")),
            smtp_user=g("SMTP_USER"),
            smtp_password=g("SMTP_PASSWORD"),
            smtp_from=g("MAIL_FROM"),
            mail_to=_liste(g("MAIL_TO")),
            # Alertes de panne : l'administrateur seul (par défaut, l'expéditeur)
            alerte_to=_liste(g("ALERT_TO") or g("SMTP_USER")),
            semaines=int(g("WEEKS", "8")),
            essais=int(g("FETCH_ATTEMPTS", "3")),
            delai_essai=int(g("FETCH_RETRY_DELAY", "300")),
            dry_run=g("DRY_RUN").lower() in {"1", "true", "oui", "yes"},
            dossier_etat=g("STATE_DIR", "/data"),
            dossier_config=g("STATE_DIR", "/data"),
            horaires_aussi=g("HORAIRES_AUSSI").lower() in {"1", "true", "oui", "yes"},
            silae_actif=g("SILAE_ACTIF", "1").lower() not in {"0", "false", "non", "no"},
            horaires_semaines=int(g("HORAIRES_WEEKS", "2")),
            horaires_couleur=g("HORAIRES_COLOR_ID") or None,
            fichier_kidsync=g("KIDSYNC_FILE"),
            url_kidsync=g("KIDSYNC_URL"),
            jeton_kidsync=g("KIDSYNC_TOKEN"),
            enfants_kidsync=tuple(x.lower() for x in _liste(g("KIDSYNC_ENFANTS", "lyam,noah"))),
            fichier_vacances=g("VACANCES_FILE") or str(VACANCES_PAR_DEFAUT),
            fichier_exceptions=g("EXCEPTIONS_FILE") or str(EXCEPTIONS_PAR_DEFAUT),
        )
