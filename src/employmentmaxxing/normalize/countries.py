"""Countries by name and by ISO 3166 code. Sources write either: "Germany", "DE" or "DEU".

Two-letter codes clash with US states (DE is Delaware, CA California, IN Indiana), so a code counts
as a country only where the source says it is one (`country_name`), or where no state has it.
"""

from __future__ import annotations

# "CODE name|other name; …": the first name is the one written out for the code.
_TABLE = """
AF afghanistan; AL albania; DZ algeria; AS american samoa; AD andorra; AO angola; AI anguilla;
AG antigua and barbuda|antigua; AR argentina; AM armenia; AW aruba; AU australia; AT austria;
AZ azerbaijan; BS bahamas|the bahamas; BH bahrain; BD bangladesh; BB barbados; BY belarus; BE belgium;
BZ belize; BJ benin; BM bermuda; BT bhutan; BO bolivia; BA bosnia and herzegovina|bosnia; BW botswana;
BR brazil|brasil; VG british virgin islands; BN brunei; BG bulgaria; BF burkina faso; BI burundi;
KH cambodia; CM cameroon; CA canada; CV cape verde|cabo verde; KY cayman islands;
CF central african republic; TD chad; CL chile; CN china; CO colombia; KM comoros;
CG republic of the congo|congo; CD democratic republic of the congo; CR costa rica;
CI ivory coast|cote d'ivoire|côte d'ivoire; HR croatia; CU cuba; CW curacao|curaçao; CY cyprus;
CZ czech republic|czechia; DK denmark; DJ djibouti; DM dominica; DO dominican republic; EC ecuador;
EG egypt; SV el salvador; GQ equatorial guinea; ER eritrea; EE estonia; SZ eswatini; ET ethiopia;
FO faroe islands; FJ fiji; FI finland; FR france; GF french guiana; PF french polynesia; GA gabon;
GM gambia; GE republic of georgia; DE germany|deutschland; GH ghana; GI gibraltar; GR greece;
GL greenland; GD grenada; GP guadeloupe; GU guam; GT guatemala; GG guernsey; GN guinea;
GW guinea-bissau; GY guyana; HT haiti; HN honduras; HK hong kong; HU hungary; IS iceland; IN india;
ID indonesia; IR iran; IQ iraq; IE ireland|republic of ireland; IM isle of man; IL israel; IT italy;
JM jamaica; JP japan; JE jersey; JO jordan; KZ kazakhstan; KE kenya; KI kiribati; XK kosovo; KW kuwait;
KG kyrgyzstan; LA laos; LV latvia; LB lebanon; LS lesotho; LR liberia; LY libya; LI liechtenstein;
LT lithuania; LU luxembourg; MO macau|macao; MG madagascar; MW malawi; MY malaysia; MV maldives;
ML mali; MT malta; MH marshall islands; MQ martinique; MR mauritania; MU mauritius; MX mexico|méxico;
FM micronesia; MD moldova; MC monaco; MN mongolia; ME montenegro; MA morocco; MZ mozambique;
MM myanmar|burma; NA namibia; NR nauru; NP nepal; NL netherlands|the netherlands|holland;
NC new caledonia; NZ new zealand; NI nicaragua; NE niger; NG nigeria; KP north korea;
MK north macedonia|macedonia; MP northern mariana islands; NO norway; OM oman; PK pakistan; PW palau;
PS palestine; PA panama; PG papua new guinea; PY paraguay; PE peru; PH philippines|the philippines;
PL poland; PT portugal; PR puerto rico; QA qatar; RE reunion|réunion; RO romania; RU russia; RW rwanda;
KN saint kitts and nevis; LC saint lucia; VC saint vincent and the grenadines; WS samoa; SM san marino;
ST sao tome and principe; SA saudi arabia; SN senegal; RS serbia; SC seychelles; SL sierra leone;
SG singapore; SX sint maarten; SK slovakia; SI slovenia; SB solomon islands; SO somalia;
ZA south africa; KR south korea|korea|republic of korea; SS south sudan; ES spain|españa; LK sri lanka;
SD sudan; SR suriname; SE sweden; CH switzerland; SY syria; TW taiwan; TJ tajikistan; TZ tanzania;
TH thailand; TL timor-leste|east timor; TG togo; TO tonga; TT trinidad and tobago; TN tunisia;
TR turkey|türkiye|turkiye; TM turkmenistan; TC turks and caicos islands; TV tuvalu;
VI us virgin islands; UG uganda; UA ukraine;
AE united arab emirates|uae; GB united kingdom|uk|great britain|england|scotland|wales|northern ireland;
US united states|united states of america|usa|us|america; UY uruguay; UZ uzbekistan; VU vanuatu;
VE venezuela; VN vietnam|viet nam; YE yemen; ZM zambia; ZW zimbabwe
"""
# The three-letter codes careers pages use most.
_ALPHA3 = (
    "USA US GBR GB CAN CA DEU DE FRA FR ESP ES PRT PT ITA IT NLD NL BEL BE CHE CH AUT AT SWE SE NOR NO "
    "DNK DK FIN FI POL PL CZE CZ ROU RO GRC GR HUN HU BGR BG IRL IE ISR IL IND IN SGP SG JPN JP CHN CN "
    "HKG HK KOR KR TWN TW AUS AU NZL NZ PHL PH IDN ID MYS MY THA TH VNM VN MEX MX BRA BR ARG AR COL CO "
    "CHL CL PER PE ZAF ZA NGA NG KEN KE EGY EG ARE AE SAU SA TUR TR UKR UA SRB RS HRV HR"
)

# Large cities whose country code is also a US state's: "Berlin, DE", "Bengaluru, IN", "Toronto, CA".
_CITIES = {
    "DE": "berlin munich münchen hamburg frankfurt cologne köln stuttgart düsseldorf leipzig dresden",
    "IN": "bangalore bengaluru hyderabad mumbai pune chennai delhi noida gurgaon gurugram kolkata ahmedabad",
    "CA": "toronto vancouver montreal montréal ottawa calgary edmonton winnipeg waterloo mississauga",
    "CO": "bogota bogotá medellin medellín",
    "ID": "jakarta",
    "MA": "casablanca rabat",
}
ABROAD = {city: code for code, cities in _CITIES.items() for city in cities.split()} | {"new delhi": "IN"}


def _load() -> tuple[dict[str, str], dict[str, str]]:
    by_name: dict[str, str] = {}
    by_code: dict[str, str] = {}
    for entry in _TABLE.replace("\n", " ").split(";"):
        code, _, names = entry.strip().partition(" ")
        by_code[code] = names.split("|")[0]
        by_name.update(dict.fromkeys(names.split("|"), code))
    return by_name, by_code


COUNTRIES, _NAMES = _load()  # lower-case name -> code; code -> the name to write
_words = _ALPHA3.split()
_FROM_ALPHA3 = dict(zip(_words[::2], _words[1::2], strict=True))


def country_code(token: str) -> str | None:
    """'United States' / 'USA' / 'UK' / 'Hungary' -> ISO code. Two-letter codes aren't names: "DE" in
    free text is more often Delaware, and "IT" in a title a department."""
    return COUNTRIES.get(token.strip().lower().replace(".", "") or "-")


def is_iso_code(token: str) -> bool:
    """True for a two-letter ISO country code in capitals, whatever else it may stand for."""
    return token in _NAMES


def country_name(value: object) -> str:
    """What a source's own country field says, in words the location parser reads: "DE" and "DEU"
    become "Germany" (P-147). "US" and names stay as they are."""
    text = str(value or "").strip()
    code = text.upper()
    code = _FROM_ALPHA3.get(code, code)
    if code == "US" or code not in _NAMES:
        return text
    return _NAMES[code].title()


def join_place(city: object, region: object, country: object) -> str:
    """ "City, Region, Country" from a source's separate fields, as the location parser reads it.
    Abroad the region is left out: "BE" (Berlin) and "Bavaria" would be read as another place."""
    name = country_name(country)
    parts = [str(part or "").strip() for part in (city, region)]
    if country_code(name) not in (None, "US"):
        parts = [parts[0] or parts[1]]
    return ", ".join(part for part in (*parts, name) if part)
