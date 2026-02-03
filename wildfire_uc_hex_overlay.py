# -*- coding: utf-8 -*-
r"""
Wildfire PSPS Segment UC Flag Removal Analysis
===============================================
Per Ian's SME workflow (2026-02-03):

1. Spatially join RMS stochastic ignitions (points) to H3 L7 hexagons -> count per hex
2. Query hexes where ignition count < threshold (default 30)
3. Select PSPS iso segments that intersect Alt 1A hexes (denominator)
4. Use Identity to split segments by <30 ignition hexes
5. Calculate before/after lengths -> % eligible for UC flag removal

Data location: P:\PROJECTS\Special_Projects\OWTF\UC_Flag_Circuits_20260202

"""

import arcpy
import os
import sys
import argparse
from contextlib import contextmanager

arcpy.env.overwriteOutput = True

# Default paths on P: drive
DEFAULT_DATA_ROOT = r"P:\PROJECTS\Special_Projects\OWTF\UC_Flag_Circuits_20260202"
DEFAULT_GDB = os.path.join(DEFAULT_DATA_ROOT, "UC_Flag_Circuits_20260202.gdb")

# Data sources (AGOL feature services):
DEFAULT_IGNITIONS = "https://services5.arcgis.com/z6hI6KRjKHvhNO0r/arcgis/rest/services/SCE_Stochastic_Wildfire_Database_XY_20250729/FeatureServer/0"
DEFAULT_H3_L7 = os.path.join(DEFAULT_GDB, "CA_H3_L7_SCE_NoGaps_20250701")
DEFAULT_PSPS_SEGS = "https://services5.arcgis.com/z6hI6KRjKHvhNO0r/arcgis/rest/services/Published_Segmentation_Data_Oct12020/FeatureServer/1"
DEFAULT_ALT1A = "https://services5.arcgis.com/z6hI6KRjKHvhNO0r/arcgis/rest/services/IWMS_Plus_Versions_1_thru_8_20240517/FeatureServer/9"

# AGOL auth: use --portal-user/--portal-pass or sign in via ArcGIS Pro before running


@contextmanager
def arcpy_env(**kwargs):
    """Temporarily set arcpy.env properties."""
    old = {k: getattr(arcpy.env, k) for k in kwargs}
    for k, v in kwargs.items():
        setattr(arcpy.env, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(arcpy.env, k, v)


def parse_args():
    p = argparse.ArgumentParser(
        description="PSPS Segment UC Flag Removal Analysis - identify segments in low-ignition H3 hexes."
    )
    # Input datasets
    p.add_argument("--ignitions", default=DEFAULT_IGNITIONS,
                   help="RMS stochastic ignitions point FC (default: AGOL service).")
    p.add_argument("--h3", default=DEFAULT_H3_L7,
                   help="H3 L7 polygons feature class.")
    p.add_argument("--psps", default=DEFAULT_PSPS_SEGS,
                   help="PSPS isolatable distribution segments (polyline).")
    p.add_argument("--alt1a", default=DEFAULT_ALT1A,
                   help="Alt 1A hexes (Severe Risk + UC).")
    
    # Field names (updated from arcgispro CLI inspection)
    p.add_argument("--seg-id-field", default="SEGMENTS",
                   help="Unique segment ID field on PSPS segments (default: SEGMENTS).")
    p.add_argument("--h3-id-field", default="GRID_ID",
                   help="Unique hex ID field on H3 polygons (default: GRID_ID).")
    
    # AGOL authentication
    p.add_argument("--portal-user", default=None,
                   help="Portal/AGOL username for authenticated services.")
    p.add_argument("--portal-pass", default=None,
                   help="Portal/AGOL password (or set ARCGIS_PORTAL_PASS env var).")
    
    # Parameters
    p.add_argument("--threshold", type=int, default=30,
                   help="Ignition count threshold (default: 30).")
    
    # Outputs
    p.add_argument("--out", required=True,
                   help="Output feature class with segment metrics.")
    p.add_argument("--qc", required=True,
                   help="Output QC table path.")
    p.add_argument("--out-hex", default=None,
                   help="Optional: Output H3 hexes with ignition counts.")
    
    # Processing options
    p.add_argument("--wkid", type=int, default=3310,
                   help="Analysis WKID for length calcs (default: 3310 NAD83 CA Albers).")
    p.add_argument("--scratch", default=None,
                   help="Scratch workspace (default: scratchGDB).")
    return p.parse_args()


def ensure_projected(in_fc, wkid, scratch, name_suffix):
    """Project to target WKID if necessary; return projected feature class."""
    desc = arcpy.Describe(in_fc)
    sr = desc.spatialReference
    target_sr = arcpy.SpatialReference(wkid)
    if sr and sr.factoryCode == target_sr.factoryCode:
        return in_fc  # already in desired SR
    out_fc = os.path.join(scratch, f"{desc.baseName}_{name_suffix}")
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)
    arcpy.management.Project(in_fc, out_fc, target_sr)
    arcpy.AddMessage(f"  Projected {desc.baseName} -> WKID {wkid}")
    return out_fc


def spatial_join_count_ignitions(h3_fc, ignitions_fc, h3_id_field, scratch):
    """
    Spatial join ignition points to H3 hexes, counting points per hex.
    Returns FC with JOIN_COUNT field.
    """
    out_fc = os.path.join(scratch, "H3_with_IgnitionCount")
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)
    
    # Spatial Join with JOIN_COUNT
    arcpy.analysis.SpatialJoin(
        target_features=h3_fc,
        join_features=ignitions_fc,
        out_feature_class=out_fc,
        join_operation="JOIN_ONE_TO_ONE",
        join_type="KEEP_ALL",
        match_option="CONTAINS"
    )
    
    # Get count stats
    total_hex = int(arcpy.management.GetCount(out_fc)[0])
    with arcpy.da.SearchCursor(out_fc, ["Join_Count"]) as cur:
        counts = [r[0] for r in cur]
    total_ignitions = sum(counts)
    arcpy.AddMessage(f"  {total_hex} hexes, {total_ignitions} total ignitions joined")
    
    return out_fc


def filter_hexes_under_threshold(h3_with_counts_fc, threshold, scratch):
    """Filter H3 hexes where Join_Count < threshold."""
    where = f"Join_Count < {threshold}"
    out_fc = os.path.join(scratch, "H3_LT_Threshold")
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)
    
    lyr = "h3_filter_lyr"
    if arcpy.Exists(lyr):
        arcpy.management.Delete(lyr)
    arcpy.management.MakeFeatureLayer(h3_with_counts_fc, lyr, where_clause=where)
    
    count = int(arcpy.management.GetCount(lyr)[0])
    arcpy.AddMessage(f"  {count} hexes with ignition count < {threshold}")
    
    arcpy.management.CopyFeatures(lyr, out_fc)
    arcpy.management.Delete(lyr)
    return out_fc


def select_segs_in_alt1a(psps_fc, alt1a_fc, scratch):
    """
    Select PSPS segments that intersect Alt 1A hexes.
    This establishes the 'denominator' - segments eligible for analysis.
    """
    out_fc = os.path.join(scratch, "PSPS_in_Alt1A")
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)
    
    lyr = "psps_sel_lyr"
    if arcpy.Exists(lyr):
        arcpy.management.Delete(lyr)
    arcpy.management.MakeFeatureLayer(psps_fc, lyr)
    
    arcpy.management.SelectLayerByLocation(
        in_layer=lyr,
        overlap_type="INTERSECT",
        select_features=alt1a_fc,
        selection_type="NEW_SELECTION"
    )
    
    count = int(arcpy.management.GetCount(lyr)[0])
    arcpy.AddMessage(f"  {count} PSPS segments intersect Alt 1A (denominator)")
    
    arcpy.management.CopyFeatures(lyr, out_fc)
    arcpy.management.Delete(lyr)
    return out_fc


def identity_segs_with_hexes(psps_alt1a_fc, h3_lt_threshold_fc, seg_id_field, scratch):
    """
    Use Identity to split PSPS segments by <threshold ignition hexes.
    Returns FC with segments split at hex boundaries.
    """
    out_fc = os.path.join(scratch, "PSPS_Identity_H3")
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)
    
    arcpy.analysis.Identity(
        in_features=psps_alt1a_fc,
        identity_features=h3_lt_threshold_fc,
        out_feature_class=out_fc,
        join_attributes="ALL"
    )
    
    count = int(arcpy.management.GetCount(out_fc)[0])
    arcpy.AddMessage(f"  Identity produced {count} segment pieces")
    return out_fc


def compute_segment_metrics(identity_fc, psps_alt1a_fc, seg_id_field, out_fc, h3_id_field):
    """
    Calculate before/after lengths and % for each original segment.
    
    Output fields:
    - ORIG_LEN_M: Original segment length (before split)
    - LEN_IN_LT30_M: Length within <30 ignition hexes
    - PCT_IN_LT30: Percentage of segment in <30 hexes
    - IN_LT30_HEX: TRUE if any portion is in <30 hex
    """
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)
    
    # First, compute original lengths from the Alt1A selection (before identity)
    orig_lengths = {}
    with arcpy.da.SearchCursor(psps_alt1a_fc, [seg_id_field, "SHAPE@LENGTH"]) as cur:
        for seg_id, length in cur:
            orig_lengths[seg_id] = length
    
    arcpy.AddMessage(f"  {len(orig_lengths)} unique segments in denominator")
    
    # Compute length within <30 hexes from identity output
    # Pieces that fell within a hex will have the h3_id_field populated (not null)
    len_in_lt30 = {}
    
    # Check if h3_id_field exists in identity output
    id_fields = [f.name for f in arcpy.ListFields(identity_fc)]
    h3_field_in_identity = None
    for f in id_fields:
        if h3_id_field.upper() in f.upper():
            h3_field_in_identity = f
            break
    
    if h3_field_in_identity:
        with arcpy.da.SearchCursor(identity_fc, [seg_id_field, h3_field_in_identity, "SHAPE@LENGTH"]) as cur:
            for seg_id, h3_id, length in cur:
                if seg_id not in len_in_lt30:
                    len_in_lt30[seg_id] = 0.0
                # If h3_id is populated, this piece is inside a <30 hex
                if h3_id is not None and str(h3_id).strip() != "":
                    len_in_lt30[seg_id] += (length or 0.0)
    else:
        # Fallback: use FID_H3 or similar
        fid_field = None
        for f in id_fields:
            if f.upper().startswith("FID_") and "H3" in f.upper():
                fid_field = f
                break
        
        if fid_field:
            with arcpy.da.SearchCursor(identity_fc, [seg_id_field, fid_field, "SHAPE@LENGTH"]) as cur:
                for seg_id, fid_h3, length in cur:
                    if seg_id not in len_in_lt30:
                        len_in_lt30[seg_id] = 0.0
                    # FID >= 0 means it matched a hex
                    if fid_h3 is not None and fid_h3 >= 0:
                        len_in_lt30[seg_id] += (length or 0.0)
        else:
            arcpy.AddWarning("  Could not find H3 ID field in identity output - using Join_Count")
            with arcpy.da.SearchCursor(identity_fc, [seg_id_field, "Join_Count", "SHAPE@LENGTH"]) as cur:
                for seg_id, jc, length in cur:
                    if seg_id not in len_in_lt30:
                        len_in_lt30[seg_id] = 0.0
                    if jc is not None and jc > 0:
                        len_in_lt30[seg_id] += (length or 0.0)
    
    # Copy original segments to output and add metric fields
    arcpy.management.CopyFeatures(psps_alt1a_fc, out_fc)
    
    # Add output fields
    new_fields = [
        ("ORIG_LEN_M", "DOUBLE"),
        ("LEN_IN_LT30_M", "DOUBLE"),
        ("PCT_IN_LT30", "DOUBLE"),
        ("IN_LT30_HEX", "TEXT")
    ]
    for fld, ftype in new_fields:
        if not arcpy.ListFields(out_fc, fld):
            arcpy.management.AddField(out_fc, fld, ftype, field_length=5 if ftype == "TEXT" else None)
    
    # Update values
    update_fields = [seg_id_field, "ORIG_LEN_M", "LEN_IN_LT30_M", "PCT_IN_LT30", "IN_LT30_HEX"]
    with arcpy.da.UpdateCursor(out_fc, update_fields) as ucur:
        for row in ucur:
            seg_id = row[0]
            orig_len = orig_lengths.get(seg_id, 0.0)
            in_lt30_len = len_in_lt30.get(seg_id, 0.0)
            
            pct = 0.0
            if orig_len and orig_len > 0:
                pct = (in_lt30_len / orig_len) * 100.0
            
            in_hex = "TRUE" if in_lt30_len > 0 else "FALSE"
            ucur.updateRow([seg_id, orig_len, in_lt30_len, pct, in_hex])
    
    # Summary stats
    with arcpy.da.SearchCursor(out_fc, ["IN_LT30_HEX", "PCT_IN_LT30"]) as cur:
        rows = list(cur)
    in_hex_count = sum(1 for r in rows if r[0] == "TRUE")
    avg_pct = sum(r[1] or 0 for r in rows) / len(rows) if rows else 0
    arcpy.AddMessage(f"  {in_hex_count}/{len(rows)} segments have portion in <30 hexes")
    arcpy.AddMessage(f"  Average % in <30 hexes: {avg_pct:.1f}%")
    
    return out_fc


def write_qc_table(out_fc, seg_id_field, qc_path):
    """Emit QC table highlighting potential data issues."""
    if arcpy.Exists(qc_path):
        arcpy.management.Delete(qc_path)
    
    qc_dir = os.path.dirname(qc_path)
    qc_name = os.path.basename(qc_path)
    
    arcpy.management.CreateTable(qc_dir, qc_name)
    for name, ftype, length in [
        ("SEGMENT_ID", "TEXT", 100),
        ("ISSUE", "TEXT", 255),
        ("ORIG_LEN_M", "DOUBLE", None),
        ("LEN_IN_LT30_M", "DOUBLE", None),
        ("PCT_IN_LT30", "DOUBLE", None)
    ]:
        arcpy.management.AddField(qc_path, name, ftype, field_length=length)

    issue_count = 0
    fields = [seg_id_field, "ORIG_LEN_M", "LEN_IN_LT30_M", "PCT_IN_LT30"]
    with arcpy.da.SearchCursor(out_fc, fields) as cur, \
         arcpy.da.InsertCursor(qc_path, ["SEGMENT_ID", "ISSUE", "ORIG_LEN_M", "LEN_IN_LT30_M", "PCT_IN_LT30"]) as icur:
        for seg_id, orig, in_lt30, pct in cur:
            if orig is None or orig <= 0:
                icur.insertRow([str(seg_id), "Original length <= 0 (geometry issue)", orig, in_lt30, pct])
                issue_count += 1
            if pct is None:
                icur.insertRow([str(seg_id), "Pct is NULL (calculation issue)", orig, in_lt30, pct])
                issue_count += 1
            elif pct < 0 or pct > 100:
                icur.insertRow([str(seg_id), f"Pct out of range: {pct:.1f}%", orig, in_lt30, pct])
                issue_count += 1
            if in_lt30 is not None and orig is not None and in_lt30 > orig:
                icur.insertRow([str(seg_id), "Length in hex > original (topology issue)", orig, in_lt30, pct])
                issue_count += 1
    
    arcpy.AddMessage(f"  QC table: {issue_count} issues flagged")
    return issue_count


def main():
    args = parse_args()

    arcpy.AddMessage("=" * 70)
    arcpy.AddMessage("PSPS Segment UC Flag Removal Analysis")
    arcpy.AddMessage("=" * 70)
    arcpy.AddMessage(f"Ignition threshold: < {args.threshold}")

    # AGOL/Portal authentication if credentials provided
    if args.portal_user:
        portal_pass = args.portal_pass or os.environ.get("ARCGIS_PORTAL_PASS", "")
        if portal_pass:
            arcpy.AddMessage("\n[Auth] Signing in to ArcGIS Online...")
            try:
                arcpy.SignInToPortal("https://www.arcgis.com", args.portal_user, portal_pass)
                arcpy.AddMessage("  ✓ Signed in as: " + args.portal_user)
            except Exception as e:
                arcpy.AddWarning(f"  Portal sign-in failed: {e}")
                arcpy.AddWarning("  Proceeding without authentication (may fail on secured services)")
        else:
            arcpy.AddWarning("  --portal-user provided but no password. Set --portal-pass or ARCGIS_PORTAL_PASS env var.")

    # Resolve scratch workspace
    scratch = args.scratch
    if scratch is None:
        scratch = arcpy.env.scratchGDB or "in_memory"
    
    if scratch.lower() == "in_memory":
        scratch = "in_memory"
    elif not arcpy.Exists(scratch):
        parent = os.path.dirname(args.out)
        gdb = os.path.join(parent, "scratch_analysis.gdb")
        if not arcpy.Exists(gdb):
            arcpy.management.CreateFileGDB(parent, os.path.basename(gdb))
        scratch = gdb
    
    arcpy.AddMessage(f"Scratch workspace: {scratch}")

    with arcpy_env():
        # ===== STEP 1: Validate inputs =====
        arcpy.AddMessage("\n[1/7] Validating inputs...")
        for name, path in [("Ignitions", args.ignitions), 
                           ("H3 L7", args.h3), 
                           ("PSPS Segments", args.psps),
                           ("Alt 1A", args.alt1a)]:
            if not arcpy.Exists(path):
                raise RuntimeError(f"{name} not found: {path}")
            arcpy.AddMessage(f"  ✓ {name}: {os.path.basename(path)}")

        # ===== STEP 2: Project inputs =====
        arcpy.AddMessage(f"\n[2/7] Projecting to WKID {args.wkid}...")
        h3_proj = ensure_projected(args.h3, args.wkid, scratch, "prj")
        ign_proj = ensure_projected(args.ignitions, args.wkid, scratch, "prj")
        psps_proj = ensure_projected(args.psps, args.wkid, scratch, "prj")
        alt1a_proj = ensure_projected(args.alt1a, args.wkid, scratch, "prj")

        # ===== STEP 3: Spatial join ignitions to H3 =====
        arcpy.AddMessage("\n[3/7] Counting ignitions per H3 hex (spatial join)...")
        h3_with_counts = spatial_join_count_ignitions(h3_proj, ign_proj, args.h3_id_field, scratch)
        
        # Optionally export hex counts
        if args.out_hex:
            arcpy.AddMessage(f"  Exporting hex counts to {args.out_hex}")
            if arcpy.Exists(args.out_hex):
                arcpy.management.Delete(args.out_hex)
            arcpy.management.CopyFeatures(h3_with_counts, args.out_hex)

        # ===== STEP 4: Filter hexes < threshold =====
        arcpy.AddMessage(f"\n[4/7] Filtering hexes with < {args.threshold} ignitions...")
        h3_lt_threshold = filter_hexes_under_threshold(h3_with_counts, args.threshold, scratch)

        # ===== STEP 5: Select PSPS segs in Alt 1A (denominator) =====
        arcpy.AddMessage("\n[5/7] Selecting PSPS segments in Alt 1A (denominator)...")
        psps_alt1a = select_segs_in_alt1a(psps_proj, alt1a_proj, scratch)

        # ===== STEP 6: Identity to split segments =====
        arcpy.AddMessage("\n[6/7] Running Identity (splitting segments by <30 hexes)...")
        identity_fc = identity_segs_with_hexes(psps_alt1a, h3_lt_threshold, args.seg_id_field, scratch)

        # ===== STEP 7: Compute metrics =====
        arcpy.AddMessage("\n[7/7] Computing segment metrics...")
        out_fc = compute_segment_metrics(
            identity_fc, psps_alt1a, args.seg_id_field, args.out, args.h3_id_field
        )

        # ===== QC Table =====
        arcpy.AddMessage("\n[QC] Generating QC table...")
        write_qc_table(out_fc, args.seg_id_field, args.qc)

        # ===== Summary =====
        out_count = int(arcpy.management.GetCount(out_fc)[0])
        arcpy.AddMessage("\n" + "=" * 70)
        arcpy.AddMessage("COMPLETE")
        arcpy.AddMessage("=" * 70)
        arcpy.AddMessage(f"Output: {args.out} ({out_count} segments)")
        arcpy.AddMessage(f"QC table: {args.qc}")
        arcpy.AddMessage("\nOutput fields:")
        arcpy.AddMessage("  - ORIG_LEN_M: Original segment length (m)")
        arcpy.AddMessage("  - LEN_IN_LT30_M: Length in <30 ignition hexes (m)")
        arcpy.AddMessage("  - PCT_IN_LT30: % of segment in <30 hexes")
        arcpy.AddMessage("  - IN_LT30_HEX: TRUE/FALSE flag")


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:
        arcpy.AddError(str(ex))
        sys.exit(1)
