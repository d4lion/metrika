import re
import unicodedata

# Estándar oficial 12 dígitos: CEDI(2) + AREA(2) + CALLE(2) + MODULO(2) + NIVEL(2) + [--] + LUGAR(2)
# También tolera formato corto de 10 dígitos (sin nivel, asignando nivel '00')
CODIGO_UBICACION_REGEX = re.compile(r"^(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})?(?:--)?(\d{2})$")

VALLE_ABURRA_MUNICIPIOS = {
    "medellin",
    "bello",
    "itagui",
    "envigado",
    "sabaneta",
    "la estrella",
    "caldas",
    "copacabana",
    "girardota",
    "barbosa",
}

MUNICIPIOS_VALLE_ABURRA_DISPLAY = [
    "Medellín",
    "Bello",
    "Itagüí",
    "Envigado",
    "Sabaneta",
    "La Estrella",
    "Caldas",
    "Copacabana",
    "Girardota",
    "Barbosa",
]


class DomainError(ValueError):
    """Error de regla de negocio del dominio WMS."""


def strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.strip().lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def calcular_cobertura_valle_aburra(municipio: str) -> str:
    if strip_accents(municipio) in VALLE_ABURRA_MUNICIPIOS:
        return "DENTRO_VALLE_ABURRA"
    return "FUERA_VALLE_ABURRA"


def normalize_serial(raw_serial: str) -> str:
    cleaned = raw_serial.strip().upper().replace(" ", "").replace("\u00a0", "")
    if not cleaned:
        raise DomainError("El serial no puede estar vacío.")
    return cleaned


def normalize_ubicacion_lookup(raw_codigo: str) -> str:
    return raw_codigo.strip().replace(" ", "").replace("-", "").replace("\u00a0", "")


def parse_ubicacion_codigo(raw_codigo: str) -> dict[str, str]:
    """
    Valida y normaliza códigos de ubicación en estándar:
    CEDI(2) + AREA(2) + CALLE(2) + MODULO(2) + NIVEL(2) + [--] + LUGAR(2).
    Ejemplos válidos: '9001010101--01', '900101010101', '9002040501--02'.
    """
    cleaned = raw_codigo.strip().replace(" ", "").replace("\u00a0", "")
    match = CODIGO_UBICACION_REGEX.match(cleaned)
    if not match:
        raise DomainError(
            "Formato de ubicación inválido. Usa el estándar de 12 dígitos como '9001010101--01' (con o sin '--')."
        )
    cedi, area, calle, modulo, nivel, lugar = match.groups()
    nivel_s = nivel if nivel is not None else "00"
    norm = f"{cedi}{area}{calle}{modulo}{nivel_s}{lugar}" if nivel is not None else f"{cedi}{area}{calle}{modulo}{lugar}"
    codigo_vis = f"{cedi}{area}{calle}{modulo}{nivel_s}--{lugar}" if nivel is not None else f"{cedi}{area}{calle}{modulo}--{lugar}"
    return {
        "codigo": codigo_vis,
        "codigo_normalizado": norm,
        "cedi": cedi,
        "area": area,
        "calle": calle,
        "modulo": modulo,
        "nivel": nivel_s,
        "lugar": lugar,
    }
