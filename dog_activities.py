"""Reclasifica en Garmin Connect las salidas con Jack y Miel.

Las caminatas con perros pasan a "Walk with Dog" y las carreras con perros
a "Run with Dog". Por defecto solo se listan los cambios (modo de prueba);
para aplicarlos hay que poner DOG_RETYPE_DRY_RUN=false.
"""

import logging
import os
import re
import unicodedata

logger = logging.getLogger("garmin-sync.dogs")

# Tipos que el Forerunner usa al grabar los paseos/carreras con perros.
SOURCE_TYPES = {
    "running",
    "street_running",
    "trail_running",
    "walking",
    "casual_walking",
    "speed_walking",
}

# Regla A: palabras en el nombre de la actividad.
DOG_KEYWORDS = ("perro", "perros", "jack", "miel", "canicross", "paseo", "dog")

# Regla B: paseo lento detectado por ritmo y pulso.
WALK_MAX_KMH = 4.5
WALK_MAX_HR = 125
WALK_MIN_MINUTES = 15

# Con nombre de perros, a partir de esta velocidad se considera carrera.
RUN_MIN_KMH = 6.0


def _normalize(text):
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def _has_dog_keyword(name):
    words = set(re.findall(r"[a-z]+", _normalize(name)))
    return any(keyword in words for keyword in DOG_KEYWORDS)


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def classify(activity):
    """Devuelve "walk", "run" o None para una actividad de Garmin."""
    type_key = (activity.get("activityType") or {}).get("typeKey")
    if type_key not in SOURCE_TYPES:
        return None

    speed = _number(activity.get("averageSpeed"))  # m/s
    kmh = speed * 3.6 if speed is not None else None
    hr = _number(activity.get("averageHR"))
    minutes = (_number(activity.get("duration")) or 0) / 60

    # Regla A: el nombre menciona a los perros.
    if _has_dog_keyword(activity.get("activityName")):
        if kmh is not None and kmh >= RUN_MIN_KMH:
            return "run"
        return "walk"

    # Regla B: paseo lento, pulso bajo, sin entrenamiento estructurado.
    if (
        kmh is not None
        and hr is not None
        and kmh < WALK_MAX_KMH
        and hr < WALK_MAX_HR
        and minutes >= WALK_MIN_MINUTES
        and not activity.get("workoutId")
    ):
        return "walk"

    return None


def _type_list(activity_types):
    if isinstance(activity_types, dict):
        activity_types = next(
            (v for v in activity_types.values() if isinstance(v, list)), []
        )
    return [item for item in activity_types or [] if isinstance(item, dict)]


def _type_key(item):
    # La API personal usa "key"; Garmin Connect completo usa "typeKey".
    return str(item.get("typeKey") or item.get("key") or "").lower()


def find_dog_types(activity_types):
    """Busca en la lista de tipos de Garmin los de caminar/correr con perro."""
    found = {}
    for item in _type_list(activity_types):
        key = _type_key(item)
        if "dog" not in key:
            continue
        if "walk" in key:
            found.setdefault("walk", item)
        elif "run" in key:
            found.setdefault("run", item)
    return found


def _available_type_keys(activity_types):
    return sorted(
        {_type_key(item) for item in _type_list(activity_types)} - {""}
    )


def retype_dog_activities(activities, activity_types):
    """Detecta las actividades con perros y, si se permite, cambia su tipo."""
    dry_run = os.environ.get("DOG_RETYPE_DRY_RUN", "true").lower() != "false"
    labels = {"walk": "caminata con perros", "run": "carrera con perros"}

    candidates = []
    for activity in activities:
        if not isinstance(activity, dict):
            continue
        kind = classify(activity)
        if kind:
            candidates.append((activity, kind))

    if not candidates:
        logger.info("Perros: ninguna actividad para reclasificar")
        return

    dog_types = find_dog_types(activity_types)

    for activity, kind in candidates:
        target = dog_types.get(kind)
        logger.info(
            "Perros: %s %s '%s' (%s) -> %s: %s%s",
            activity.get("startTimeLocal"),
            activity.get("activityId"),
            activity.get("activityName"),
            (activity.get("activityType") or {}).get("typeKey"),
            labels[kind],
            _type_key(target) if target else "SIN TIPO EN GARMIN",
            " [modo prueba, sin cambios]" if dry_run else "",
        )

    missing = {kind for _, kind in candidates} - set(dog_types)
    if missing:
        logger.warning(
            "Perros: Garmin no devolvió tipo para %s. No se cambia nada. "
            "Tipos disponibles: %s",
            ", ".join(labels[k] for k in sorted(missing)),
            ", ".join(_available_type_keys(activity_types)),
        )
        return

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

    # La lista completa de Garmin Connect trae typeId y parentTypeId,
    # que hacen falta para cambiar el tipo.
    full_types = find_dog_types(garmin.get_activity_types())

    for activity, kind in candidates:
        target = full_types.get(kind)
        if (
            not target
            or target.get("typeId") is None
            or target.get("parentTypeId") is None
        ):
            logger.warning(
                "Perros: sin typeId/parentTypeId para %s; se omite %s",
                labels[kind],
                activity.get("activityId"),
            )
            continue
        garmin.set_activity_type(
            str(activity["activityId"]),
            int(target["typeId"]),
            str(target["typeKey"]),
            int(target["parentTypeId"]),
        )
        logger.info(
            "Perros: actividad %s cambiada a %s",
            activity.get("activityId"),
            target.get("typeKey"),
        )
