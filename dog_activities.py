"""Asocia a Jack y Miel las salidas grabadas con los perfiles de perros.

En el reloj hay dos perfiles: "Walk with dogs" y "Run with dogs" (también
se aceptan "Caminar con perros" y "Correr con perros").
Cuando una actividad viene de uno de ellos (su nombre lo menciona), se le
asocian los perfiles de perro de Jack y Miel en Garmin Connect, para que
aparezca con perro. El tipo de actividad (caminata o carrera) no se cambia.

Por defecto solo se listan los cambios (modo de prueba); para aplicarlos hay
que poner DOG_RETYPE_DRY_RUN=false.
"""

import logging
import os
import unicodedata

logger = logging.getLogger("garmin-sync.dogs")

# Nombres de los perfiles del reloj (sin tildes, en minúsculas).
# "with dog" cubre "Walk with dogs" y "Run with dogs" (y en singular).
DOG_PROFILE_NAMES = (
    "walk with dog",
    "run with dog",
    "caminar con perros",
    "correr con perros",
)

# Perros que se asocian, por su nombre en Garmin Connect.
DOG_NAMES = ("jack", "miel")


def _normalize(text):
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.lower().split())


def is_dog_activity(activity):
    """True si la actividad se grabó con un perfil de perros del reloj."""
    name = _normalize(activity.get("activityName"))
    return any(profile in name for profile in DOG_PROFILE_NAMES)


def _find_dog_ids(dogs):
    """Devuelve {nombre: id} de Jack y Miel entre los perfiles de perro."""
    found = {}
    for dog in dogs or []:
        if not isinstance(dog, dict):
            continue
        name = _normalize(dog.get("name"))
        dog_id = (
            dog.get("id")
            or dog.get("dogId")
            or dog.get("profileId")
            or dog.get("petId")
        )
        if name in DOG_NAMES and dog_id:
            found[name] = dog_id
    return found


def _current_dog_ids(details):
    metadata = (details or {}).get("metadataDTO") or {}
    return list(metadata.get("dogProfileIds") or [])


def tag_dog_activities(activities):
    """Asocia a Jack y Miel las actividades de los perfiles de perros."""
    dry_run = os.environ.get("DOG_RETYPE_DRY_RUN", "true").lower() != "false"

    candidates = [
        activity
        for activity in activities
        if isinstance(activity, dict) and is_dog_activity(activity)
    ]

    if not candidates:
        logger.info("Perros: ninguna actividad de los perfiles con perros")
        return

    for activity in candidates:
        logger.info(
            "Perros: %s %s '%s' (%s) -> asociar Jack y Miel%s",
            activity.get("startTimeLocal"),
            activity.get("activityId"),
            activity.get("activityName"),
            (activity.get("activityType") or {}).get("typeKey"),
            " [modo prueba, sin cambios]" if dry_run else "",
        )

    if dry_run:
        return

    email = os.environ.get("GARMIN_EMAIL")
    password = os.environ.get("GARMIN_PASSWORD")
    if not email or not password:
        logger.warning(
            "Perros: faltan GARMIN_EMAIL/GARMIN_PASSWORD; no se cambia nada"
        )
        return

    from garminconnect import Garmin

    garmin = Garmin(email, password)
    garmin.login()

    dog_ids = _find_dog_ids(garmin.get_dogs(status="active"))
    missing = [name for name in DOG_NAMES if name not in dog_ids]
    if missing:
        logger.warning(
            "Perros: no se encontraron los perfiles de %s en Garmin Connect; "
            "no se cambia nada",
            ", ".join(missing),
        )
        return

    wanted = [dog_ids[name] for name in DOG_NAMES]

    for activity in candidates:
        activity_id = activity["activityId"]
        current = _current_dog_ids(garmin.get_activity(activity_id))
        if set(wanted) <= set(current):
            logger.info("Perros: %s ya tiene a Jack y Miel", activity_id)
            continue
        # Conserva otros perros que ya estuvieran asociados.
        garmin.set_activity_dogs(activity_id, [*current, *wanted])
        logger.info("Perros: Jack y Miel asociados a %s", activity_id)


def rename_requested_activity():
    """Renombra una actividad si se pidió al lanzar el workflow a mano.

    Usa RENAME_ACTIVITY_ID y RENAME_ACTIVITY_TO. Si van vacías, no hace nada.
    Solo cambia el nombre: ni el tipo ni los perros.
    """
    activity_id = (os.environ.get("RENAME_ACTIVITY_ID") or "").strip()
    new_name = (os.environ.get("RENAME_ACTIVITY_TO") or "").strip()

    if not activity_id and not new_name:
        return
    if not activity_id.isdigit() or not new_name:
        logger.warning(
            "Renombrar: hacen falta un id numérico y un nombre; no se cambia nada"
        )
        return

    email = os.environ.get("GARMIN_EMAIL")
    password = os.environ.get("GARMIN_PASSWORD")
    if not email or not password:
        logger.warning(
            "Renombrar: faltan GARMIN_EMAIL/GARMIN_PASSWORD; no se cambia nada"
        )
        return

    from garminconnect import Garmin

    garmin = Garmin(email, password)
    garmin.login()

    before = (garmin.get_activity(activity_id) or {}).get("activityName")
    garmin.set_activity_name(activity_id, new_name)
    after = (garmin.get_activity(activity_id) or {}).get("activityName")

    if after == new_name:
        logger.info(
            "Renombrar: actividad %s cambió de '%s' a '%s'",
            activity_id, before, after,
        )
    else:
        logger.warning(
            "Renombrar: actividad %s quedó como '%s' (se pidió '%s')",
            activity_id, after, new_name,
        )
