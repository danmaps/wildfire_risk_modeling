# Wildfire Risk Modeling - PSPS Segment UC Flag Removal Analysis

ArcGIS Pro script to identify PSPS segments eligible for UC flag removal based on low ignition counts in H3 L7 hexagons.

## Workflow (per Ian's SME instructions)

1. **Spatial join** RMS stochastic ignitions (points) → H3 L7 hexes → count per hex
2. **Filter** hexes where ignition count < threshold (default 30)
3. **Select** PSPS iso segments intersecting Alt 1A hexes (denominator)
4. **Identity** split segments by filtered hexes
5. **Calculate** before/after lengths → % eligible for UC flag removal

## Data Location

```
P:\PROJECTS\Special_Projects\OWTF\UC_Flag_Circuits_20260202
├── SCE_Stochastic_Wildfire_Database_XY_20250729  (ignition points)
├── Published_Segmentation_Data_Oct12020\Segments101  (PSPS segments)
├── CA_H3_L7_NoGaps_20250701  (H3 L7 hexagons)
└── Alt_1A  (Severe Risk + UC hexagons)
```

## Usage

```bash
python wildfire_uc_hex_overlay.py \
  --ignitions "P:\...\SCE_Stochastic_Wildfire_Database_XY_20250729" \
  --h3 "P:\...\CA_H3_L7_NoGaps_20250701" \
  --psps "P:\...\Segments101" \
  --alt1a "P:\...\Alt_1A" \
  --seg-id-field "SEGMENT_ID" \
  --h3-id-field "H3_ID" \
  --threshold 30 \
  --out "C:\Output.gdb\PSPS_UC_Flag_Analysis" \
  --qc "C:\Output.gdb\PSPS_UC_Flag_QC" \
  --wkid 3310
```

## Parameters

| Parameter | Required | Default | Description |
|-----------|----------|---------|-------------|
| `--ignitions` | No | P: drive default | RMS stochastic ignitions (points) |
| `--h3` | No | P: drive default | H3 L7 polygons |
| `--psps` | No | P: drive default | PSPS isolatable segments (lines) |
| `--alt1a` | No | P: drive default | Alt 1A hexes (Severe Risk + UC) |
| `--seg-id-field` | No | SEGMENT_ID | Unique segment ID field |
| `--h3-id-field` | No | H3_ID | Unique hex ID field |
| `--threshold` | No | 30 | Ignition count threshold |
| `--out` | **Yes** | - | Output feature class |
| `--qc` | **Yes** | - | Output QC table |
| `--out-hex` | No | - | Optional: export hex counts |
| `--wkid` | No | 3310 | Analysis CRS (CA Albers) |

## Output Fields

| Field | Description |
|-------|-------------|
| `ORIG_LEN_M` | Original segment length (meters) |
| `LEN_IN_LT30_M` | Length within <30 ignition hexes |
| `PCT_IN_LT30` | % of segment in <30 hexes |
| `IN_LT30_HEX` | TRUE/FALSE flag |

## QC Table

Flags issues for iteration:
- Original length ≤ 0
- NULL percentages
- Percentages outside [0, 100]
- Length in hex > original length
