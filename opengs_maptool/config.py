# Main Window
TITLE = "OpenGS - Map Tool"
WINDOW_SIZE_WIDTH = 1100
WINDOW_SIZE_HEIGHT = 950
VERSION = "0.5"

# Land Province slider
LAND_PROVINCES_MIN = 100
LAND_PROVINCES_MAX = 100000
LAND_PROVINCES_DEFAULT = 3000
LAND_PROVINCES_TICK = 200
LAND_PROVINCES_STEP = 100

# Ocean Province slider
OCEAN_PROVINCES_MIN = 0
OCEAN_PROVINCES_MAX = 10000
OCEAN_PROVINCES_DEFAULT = 300
OCEAN_PROVINCES_TICK = 20
OCEAN_PROVINCES_STEP = 10

# Land Territory slider
LAND_TERRITORIES_MIN = 100
LAND_TERRITORIES_MAX = 10000
LAND_TERRITORIES_DEFAULT = 3000
LAND_TERRITORIES_TICK = 200
LAND_TERRITORIES_STEP = 100

# Ocean Territory slider
OCEAN_TERRITORIES_MIN = 0
OCEAN_TERRITORIES_MAX = 1000
OCEAN_TERRITORIES_DEFAULT = 300
OCEAN_TERRITORIES_TICK = 20
OCEAN_TERRITORIES_STEP = 10

# Default land map color code
DEFAULT_LAND_COLOR = (122, 122, 122)  # RGB
DEFAULT_OCEAN_COLOR = (5, 20, 18)
DEFAULT_LAKE_COLOR = (0, 255, 0)

# Boundary Map Color Code
BOUNDARY_COLOR = (0, 0, 0)

# Image Import
MAX_IMAGE_PIXELS = 300000000

# Generation algorithm
LLOYD_ITERATIONS = 4

# An island smaller than this share of the average territory area is not
# given a territory of its own: it joins the nearest territory (as an exclave),
# so the territory count is not multiplied by every tiny speck of land.
TERRITORY_ISLAND_SEED_MIN_SHARE = 0.25

# Island provinces smaller than this share of the average land province of
# their territory are merged into the nearest province of that territory, so an
# archipelago becomes a few island groups instead of a province per island.
# Scales with province density: larger provinces gather more islands. 0 = off.
PROVINCE_ISLAND_MERGE_MIN_SHARE = 0.5

# Jagged Land Border Amplitud Factor
JAGGED_BORDER_LAND_AMPLITUDE_DEFAULT = 12  # fraction of avg seed spacing used as noise.  Slider value (divided by ..._DIVISOR = 0.12)
JAGGED_BORDER_LAND_AMPLITUDE_MIN = 0
JAGGED_BORDER_LAND_AMPLITUDE_MAX  = 50
JAGGED_BORDER_LAND_AMPLITUDE_TICK = 1
JAGGED_BORDER_LAND_AMPLITUDE_STEP = 1
JAGGED_BORDER_LAND_AMPLITUDE_DIVISOR = 100

# Jagged Ocean Border Amplitud Factor
JAGGED_BORDER_OCEAN_AMPLITUDE_DEFAULT = 12  # fraction of avg seed spacing used as noise.  Slider value (divided by ..._DIVISOR = 0.12)
JAGGED_BORDER_OCEAN_AMPLITUDE_MIN = 0
JAGGED_BORDER_OCEAN_AMPLITUDE_MAX  = 50
JAGGED_BORDER_OCEAN_AMPLITUDE_TICK = 1
JAGGED_BORDER_OCEAN_AMPLITUDE_STEP = 1
JAGGED_BORDER_OCEAN_AMPLITUDE_DIVISOR = 100

# Shape of the border displacement field
# The border between two regions is the argmin of a distance field, so it is a
# straight line by construction. Borders are made to look hand drawn by querying
# that field in a displaced coordinate space, using fractal (1/f) noise so that
# every scale is represented: one bend per cell down to pixel-scale raggedness.
# Border style: the pre-0.4.1 single octave jitter (default) or the fractal warp.
# Kept as a project setting so existing maps and workflows can reproduce the
# old look, and so the two can be compared side by side.
JAGGED_STYLE_FRACTAL = "fractal"
JAGGED_STYLE_SINGLE_OCTAVE = "single_octave"
JAGGED_STYLE_DEFAULT = JAGGED_STYLE_SINGLE_OCTAVE
JAGGED_STYLE_LABELS = {
    JAGGED_STYLE_SINGLE_OCTAVE: "Classic",
    JAGGED_STYLE_FRACTAL: "Fractal",
}
# Classic style: noise cell size as a fraction of the average seed spacing.
JAGGED_SINGLE_OCTAVE_CELL_DIVISOR = 4.0

# Region growth mode:
#   "voronoi"  - classic nearest-seed growth (borders get their look from the
#                border style)
#   "geodesic" - cost-field growth: province borders follow the terrain
#                (Dijkstra over the terrain cost image, see TERRAIN_GROWTH_COST)
REGION_GROWTH_GEODESIC = "geodesic"
REGION_GROWTH_VORONOI = "voronoi"
REGION_GROWTH_DEFAULT = REGION_GROWTH_GEODESIC
REGION_GROWTH_LABELS = {
    REGION_GROWTH_GEODESIC: "Geodesic (follow terrain)",
    REGION_GROWTH_VORONOI: "Classic (nearest seed)",
}

# Cost of growing a province into a pixel of each terrain type (geodesic mode).
# Higher = the border avoids that terrain. Missing types cost 0.
TERRAIN_GROWTH_COST: dict[str, float] = {
    "mountain": 60.0,
    "hills": 25.0,
    "marsh": 25.0,
    "jungle": 12.0,
    "forest": 8.0,
    "desert": 15.0,
    "urban": 0.0,
    "plains": 0.0,
    "deep_ocean": 0.0,
    "shallow_sea": 0.0,
    "fjords": 0.0,
    "lakes": 0.0,
}
# Extra cost for sitting on a boundary between two terrain types, so borders
# run along the landscape instead of cutting across it.
FEATURE_LINE_COST = 140.0
# Random 0..N cost added per pixel: flat cost plateaus make the flood break ties
# along grid directions (straight orthogonal borders).
TERRAIN_GROWTH_DITHER = 3
# Traversal cost of a pixel is 1 + terrain cost / scale, so a mountain pixel
# (cost 60) costs 2.5x a plain one with scale 40.
GEODESIC_COST_SCALE = 40.0
# Majority filter passes that round the staircase corners the flood leaves.
GEODESIC_SMOOTH_PASSES = 2

# Shape style of generated regions.
#   "even"   - uniform cell sizes and convex cells (the classic engine)
#   "varied" - organic, unequal shapes: the seed space is warped at a low
#              frequency (cells stretch and bend), each seed gets a growth bias
#              so province sizes spread out, and terrain feature lines cost
#              more so borders still settle on the landscape.
SHAPE_STYLE_EVEN = "even"
SHAPE_STYLE_VARIED = "varied"
SHAPE_STYLE_DEFAULT = SHAPE_STYLE_EVEN
SHAPE_STYLE_LABELS = {
    SHAPE_STYLE_EVEN: "Even",
    SHAPE_STYLE_VARIED: "Varied",
}
# domain_warp: amplitude of the seed-space warp, in average seed spacings
# size_variation: std of the per-seed growth bias, in average seed spacings
# feature_line_cost: growth cost of a terrain-type boundary pixel (geodesic)
SHAPE_STYLE_PRESETS = {
    SHAPE_STYLE_EVEN: {
        "domain_warp": 0.0,
        "size_variation": 0.0,
        "feature_line_cost": FEATURE_LINE_COST,
    },
    SHAPE_STYLE_VARIED: {
        "domain_warp": 0.4,
        "size_variation": 0.8,
        "feature_line_cost": 220.0,
    },
}
# Wavelength of the domain warp noise, in average seed spacings.
DOMAIN_WARP_WAVELENGTH = 3.0

JAGGED_DETAIL = 1.1             # spectral falloff: higher = smoother, softer borders
JAGGED_VARIATION = 0.6          # 0 = every border wobbles alike, 1 = strong variety
JAGGED_MIN_WAVELENGTH = 2.0     # px, finest feature the field may produce

# Sliver provinces: provinces with fewer pixels than this are merged into the
# neighbour they share the most border with. 0 = off.
MIN_PROVINCE_PX_MIN = 0
MIN_PROVINCE_PX_MAX = 120
MIN_PROVINCE_PX_TICK = 10
MIN_PROVINCE_PX_STEP = 1
MIN_PROVINCE_PX_DEFAULT = 0
JAGGED_SEED = None              # None -> a new pattern each run, int -> reproducible

# Map location for the GeoJSON exports: the image's projection. The edges
# themselves (west, south, east, north) are a project setting.
GEO_PROJECTION_EQUIRECTANGULAR = "equirectangular"
GEO_PROJECTION_MERCATOR = "mercator"
GEO_PROJECTION_DEFAULT = GEO_PROJECTION_EQUIRECTANGULAR
GEO_PROJECTION_LABELS = {
    GEO_PROJECTION_EQUIRECTANGULAR: "Latitude/longitude grid (equirectangular)",
    GEO_PROJECTION_MERCATOR: "Web Mercator (web maps, map tiles)",
}
MERCATOR_MAX_LATITUDE = 85.0511287798

# Reproducible maps: None = a new map every run, any int = the same map.
# Seeds seed placement, Lloyd relaxation and (when JAGGED_SEED is unset) the
# border warp, so the same inputs give the same map.
PROJECT_SEED: int | None = None

# Number Series
PROVINCE_ID_PREFIX = "PRV"
PROVINCE_ID_START = 1
PROVINCE_ID_END = 999999
TERRITORY_ID_PREFIX = "TRT"
TERRITORY_ID_START = 1
TERRITORY_ID_END = 999999

# Density Image
DEFAULT_DENSITY_GREY = 128
DENSITY_STRENGTH_DEFAULT = 20  # Slider value (divided by DENSITY_STRENGTH_DIVISOR = 2.0)
DENSITY_STRENGTH_MIN = 0
DENSITY_STRENGTH_MAX = 50
DENSITY_STRENGTH_TICK = 5
DENSITY_STRENGTH_STEP = 1
DENSITY_STRENGTH_DIVISOR = 10 # Divides all of the above values to get the actual strength factor used in the algorithm

# Default Terrain Types — color: (R, G, B)
DEFAULT_LAND_TERRAIN_TYPES = {
    "forest":   (89, 199, 85),
    "hills":    (248, 255, 153),
    "mountain": (157, 192, 208),
    "plains":   (255, 129, 66),
    "urban":    (120, 120, 120),
    "jungle":   (127, 191, 0),
    "marsh":    (76, 96, 35),
    "desert":   (255, 127, 0),
}

DEFAULT_NAVAL_TERRAIN_TYPES = {
    "deep_ocean":   (2, 38, 150),
    "shallow_sea":  (56, 118, 217),
    "fjords":       (75, 162, 198),
}

DEFAULT_LAKE_TERRAIN_TYPES = {
    "lakes": (58, 91, 255),
}

# Console message colors
CONSOLE_COMMAND_COLOR = "#cf1374"
CONSOLE_NORMAL_COLOR = "#FFFFFF"
CONSOLE_INFO_COLOR = "#0958d9"
CONSOLE_SUCCESS_COLOR = "#7cb305"
CONSOLE_WARNING_COLOR = "#fadb14"
CONSOLE_ERROR_COLOR = "#cf1322"

# Guardrails
# While a territory or province map is generating, disable the image import
# buttons and both generate buttons, so the inputs cannot change underneath a
# running job and produce a map that disagrees with its own source images.
# Re-enabled as soon as the job finishes, fails or is cancelled.
GUARDRAILS = True

# Remaining time shown on progress notifications, in seconds
REMAINING_TIME_WINDOW = 10.0          # speed is averaged over this long
REMAINING_TIME_MIN_ELAPSED = 1.0      # no estimate before this, it would be a guess
REMAINING_TIME_SAMPLE_INTERVAL = 0.1

# Others
GITHUB_URL = "https://github.com/Thomas-Holtvedt/opengs-maptool"
CONSOLE_HELP_URL = f"{GITHUB_URL}/tree/v{VERSION}/docs/console_guide.md"
DISCORD_URL = "https://discord.gg/6pRc9f6g6S"

# Logging Configuration
from opengs_maptool.simple_types import LoggingLevel, LoggerCategoryConfiguration
LOG_FORMAT = '%(asctime)s - %(levelname)s - %(message)s'
LOG_DATE_FORMAT = '%Y-%m-%d %H:%M:%S'
LOG_MAX_BACKUPS = 10  # Number of rotated log files to keep
LOG_DIR_NAME = 'opengs-maptool'  # Directory name for logs (inside platform-specific path)

# Category-based logging config
################################################################################################
# IMPORTANT: Syncronize with logging_service.py:CategoryLoggerRegistry._initialize_from_config #
################################################################################################
LOG_CATEGORIES: dict[str, LoggerCategoryConfiguration] = {
    "task_progress": LoggerCategoryConfiguration(
        prefix="[Task Progress]",
        level=LoggingLevel.DEBUG,
        enabled=True,
    ),
    "export": LoggerCategoryConfiguration(
        prefix="[Export]",
        level=LoggingLevel.ERROR,
        enabled=True,
    ),
    "command": LoggerCategoryConfiguration(
        prefix="[Command]",
        level=LoggingLevel.ERROR,
        enabled=True,
    ),
}
