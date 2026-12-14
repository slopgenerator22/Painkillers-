APP_NAME = "Painkillers"
GUI_VERSION = "1.0.0"

APP_REPO = "slopgenerator22/Painkillers-"   # GitHub: проверка новых версий Painkillers
UPSTREAM_REPO = "https://github.com/Flowseal/zapret-discord-youtube"

# Значения по умолчанию на случай, если разобрать service.bat не удалось.
# В обычной работе URL читаются из самого service.bat.
DEFAULT_VERSION_URL = (
    "https://raw.githubusercontent.com/Flowseal/zapret-discord-youtube/main/.service/version.txt"
)
DEFAULT_RELEASE_URL = "https://github.com/Flowseal/zapret-discord-youtube/releases/tag/"
DEFAULT_DOWNLOAD_URL = "https://github.com/Flowseal/zapret-discord-youtube/releases/latest"
DEFAULT_IPSET_URL = (
    "https://raw.githubusercontent.com/Flowseal/zapret-discord-youtube/refs/heads/main/"
    ".service/ipset-service.txt"
)
DEFAULT_HOSTS_URL = (
    "https://raw.githubusercontent.com/Flowseal/zapret-discord-youtube/refs/heads/main/"
    ".service/hosts"
)

SERVICE_NAME = "zapret"
WINDIVERT_SERVICES = ("WinDivert", "WinDivert14")
WINWS_NAMES = ("winws.exe", "winws2.exe")
WINWS_EXE = "winws2.exe"
SERVICE_REG_PATH = r"System\CurrentControlSet\Services\zapret"
SERVICE_REG_VALUE = "zapret-discord-youtube"

# Маркер режима IPSet «none» (service.bat: ipset_switch_status)
IPSET_NONE_MARKER = "203.0.113.113/32"

# Порт-заглушка, когда Game Filter выключен (service.bat: game_switch_status)
GAME_FILTER_OFF_PORT = "12"
GAME_FILTER_DEFAULT_RANGE = "1024-65535"
