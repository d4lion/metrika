import re
import unicodedata

# Soporta ubicaciones de 10 dígitos (90010101--01) o 12 dígitos (9002040501--02) con o sin '--'
CODIGO_UBICACION_REGEX = re.compile(r"^(\d{2})(\d{2})(\d{2})(\d{2,4})(?:--)?(\d{2})$")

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
    Valida y normaliza códigos de ubicación de 10 o 12 dígitos.
    Ejemplos válidos: '90010101--01', '9001010101', '9002040501--02', '900204050102'.
    """
    cleaned = raw_codigo.strip().replace(" ", "").replace("\u00a0", "")
    match = CODIGO_UBICACION_REGEX.match(cleaned)
    if not match:
        raise DomainError(
            "Formato de ubicación inválido. Usa códigos como '90010101--01' o '9002040501--02' (con o sin '--')."
        )
    cedi, area, calle, modulo, lugar = match.groups()
    return {
        "codigo": f"{cedi}{area}{calle}{modulo}--{lugar}",
        "codigo_normalizado": f"{cedi}{area}{calle}{modulo}{lugar}",
        "cedi": cedi,
        "area": area,
        "calle": calle,
        "modulo": modulo,
        "lugar": lugar,
    }
