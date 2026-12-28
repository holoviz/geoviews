import logging
import sys
from contextlib import suppress

import numpy as np
import pandas as pd
import param
from cartopy import crs as ccrs
from holoviews.core.data import MultiInterface
from holoviews.core.util import cartesian_product, get_param_values
from holoviews.operation import Operation
from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.geometry.collection import GeometryCollection

from ..data import GeoPandasInterface
from ..element import (
    RGB,
    Contours,
    EdgePaths,
    Graph,
    HexTiles,
    Image,
    Labels,
    Nodes,
    Path,
    Points,
    Polygons,
    QuadMesh,
    Rectangles,
    Segments,
    Shape,
    VectorField,
    WindBarbs,
)
from ..util import (
    _central_longitude,
    geom_dict_to_array_dict,
    path_to_geom_dicts,
    polygons_to_geom_dicts,
    project_extents,
    wrap_cylindrical_projection_lons,
)


def _make_valid(geom, proj_geom, crs):
    from shapely.validation import make_valid

    with suppress(Exception):
        proj_geom_valid = make_valid(proj_geom)

        if isinstance(proj_geom_valid, GeometryCollection):
            proj_geom_list = [g for g in proj_geom_valid.geoms if isinstance(g, type(geom))]
            if len(proj_geom_list) == 1:
                proj_geom = proj_geom_list[0]

    return proj_geom


def _is_constant_values(arr):
    """Return (True, constant_value) if all non-missing values in arr are equal."""
    if len(arr) == 0:
        return True, None
    series = pd.Series(arr) if pd is not None else None
    if series is not None:
        non_na = series.dropna()
        if len(non_na) == 0:
            return True, arr[0]
        first = non_na.iloc[0]
        if bool((non_na == first).all()):
            return True, first
        return False, None
    first = arr[0]
    if np.all(arr == first):
        return True, first
    return False, None


def _project_line_with_samples(geom, crs, proj):
    """Project a LineString/MultiLineString segment-by-segment, tracking source
    interpolation parameters for each projected vertex.
    """
    if geom.geom_type == "LineString":
        subgeoms = [geom]
    elif geom.geom_type == "MultiLineString":
        subgeoms = list(geom.geoms)
    else:
        return None

    out_xs = []
    out_ys = []
    samples = []

    for sub_idx, subgeom in enumerate(subgeoms):
        coords = np.asarray(subgeom.coords, dtype=float)
        n_coords = len(coords)
        if n_coords == 0:
            continue
        if n_coords == 1:
            pt = proj.transform_points(crs, coords[:1, 0], coords[:1, 1])[0, :2]
            if np.all(np.isfinite(pt)):
                if out_xs:
                    out_xs.append(np.nan)
                    out_ys.append(np.nan)
                    samples.append(None)
                out_xs.append(float(pt[0]))
                out_ys.append(float(pt[1]))
                samples.append((sub_idx, 0, 0, 0.0))
            continue

        need_break = True
        for i in range(n_coords - 1):
            seg = LineString([coords[i], coords[i + 1]])
            try:
                seg_proj = proj.project_geometry(seg, crs)
            except Exception:
                need_break = True
                continue

            if seg_proj.geom_type == "LineString":
                parts = [seg_proj] if len(seg_proj.coords) >= 1 else []
            elif hasattr(seg_proj, "geoms"):
                parts = [
                    p for p in seg_proj.geoms if p.geom_type == "LineString" and len(p.coords) >= 1
                ]
            else:
                parts = []

            if not parts:
                need_break = True
                continue

            part_coords = [np.asarray(p.coords, dtype=float)[:, :2] for p in parts]
            part_cum_dists = []
            running_dist = 0.0
            for pc in part_coords:
                if len(pc) > 1:
                    dists = np.hypot(np.diff(pc[:, 0]), np.diff(pc[:, 1]))
                    cum = np.concatenate(([0.0], np.cumsum(dists)))
                else:
                    cum = np.array([0.0])
                part_cum_dists.append(cum + running_dist)
                running_dist = float(part_cum_dists[-1][-1])

            if running_dist > 0:
                part_fracs = [cum / running_dist for cum in part_cum_dists]
            else:
                part_fracs = [np.linspace(0.0, 1.0, len(pc)) for pc in part_coords]
            part_fracs[0][0] = 0.0
            part_fracs[-1][-1] = 1.0

            for part_idx, (pc, pfracs) in enumerate(zip(part_coords, part_fracs)):
                if part_idx > 0:
                    need_break = True
                start_idx = 0
                if (
                    not need_break
                    and out_xs
                    and np.allclose([out_xs[-1], out_ys[-1]], pc[0], atol=1e-9, rtol=0)
                ):
                    start_idx = 1
                elif out_xs:
                    out_xs.append(np.nan)
                    out_ys.append(np.nan)
                    samples.append(None)

                for j in range(start_idx, len(pc)):
                    out_xs.append(float(pc[j, 0]))
                    out_ys.append(float(pc[j, 1]))
                    samples.append((sub_idx, i, i + 1, float(pfracs[j])))
                need_break = False

    if not out_xs:
        return None
    return np.asarray(out_xs, dtype=float), np.asarray(out_ys, dtype=float), samples


def _interpolate_column(arr, n_proj, sub_slices, samples):
    """Map a source value array onto projected line vertices."""
    dtype = arr.dtype
    is_float = np.issubdtype(dtype, np.floating)
    is_numeric = np.issubdtype(dtype, np.number) and not np.issubdtype(dtype, np.complexfloating)
    is_datetime = np.issubdtype(dtype, np.datetime64) or np.issubdtype(dtype, np.timedelta64)

    if is_numeric and not is_float:
        out = np.empty(n_proj, dtype=float)
        for idx, sample in enumerate(samples):
            if sample is None:
                out[idx] = np.nan
            else:
                sub_idx, i0, i1, frac = sample
                s_arr = sub_slices[sub_idx]
                v0, v1 = float(s_arr[i0]), float(s_arr[i1])
                if frac == 0.0:
                    out[idx] = v0
                elif frac == 1.0:
                    out[idx] = v1
                else:
                    out[idx] = v0 + frac * (v1 - v0)
        return out

    if is_float:
        out = np.empty(n_proj, dtype=dtype)
        for idx, sample in enumerate(samples):
            if sample is None:
                out[idx] = np.nan
            else:
                sub_idx, i0, i1, frac = sample
                s_arr = sub_slices[sub_idx]
                v0, v1 = s_arr[i0], s_arr[i1]
                if frac == 0.0:
                    out[idx] = v0
                elif frac == 1.0:
                    out[idx] = v1
                else:
                    out[idx] = v0 + frac * (v1 - v0)
        return out

    if is_datetime:
        unit = np.datetime_data(dtype)[0]
        nat_obj = (
            np.datetime64("NaT", unit)
            if np.issubdtype(dtype, np.datetime64)
            else np.timedelta64("NaT", unit)
        )
        nat_int = int(nat_obj.astype("int64"))
        int_slices = [s.astype("int64") for s in sub_slices]
        out = np.empty(n_proj, dtype=dtype)
        for idx, sample in enumerate(samples):
            if sample is None:
                out[idx] = nat_obj
            else:
                sub_idx, i0, i1, frac = sample
                s_arr = int_slices[sub_idx]
                v0, v1 = int(s_arr[i0]), int(s_arr[i1])
                if nat_int in (v0, v1):
                    out[idx] = (s_arr[i0] if frac < 0.5 else s_arr[i1]).astype(dtype)
                elif frac == 0.0:
                    out[idx] = np.int64(v0).astype(dtype)
                elif frac == 1.0:
                    out[idx] = np.int64(v1).astype(dtype)
                else:
                    interp = v0 + round(frac * float(v1 - v0))
                    out[idx] = np.int64(interp).astype(dtype)
        return out

    out_dtype = np.dtype(object) if np.issubdtype(dtype, np.str_) else dtype
    out = np.empty(n_proj, dtype=out_dtype)
    is_object = out_dtype.kind == "O"
    for idx, sample in enumerate(samples):
        if sample is None:
            out[idx] = None if is_object else arr[0]
        else:
            sub_idx, i0, i1, frac = sample
            s_arr = sub_slices[sub_idx]
            out[idx] = s_arr[i0] if frac < 0.5 else s_arr[i1]
    return out


def _fill_constant(dtype, const_val, length, is_nan):
    """Build a constant array of the given length, preserving dtype."""
    if np.issubdtype(dtype, np.floating):
        filled = np.full(length, const_val, dtype=dtype)
        filled[is_nan] = np.nan
        return filled
    return np.full(length, const_val, dtype=dtype)


def _align_projected_path(orig_geom, arr_dict, x_name, y_name, crs, proj):
    """Ensure non-coordinate array columns match projected coordinate length."""
    px = arr_dict[x_name]
    n_proj = len(px)
    mismatched = {}
    for key, val in arr_dict.items():
        if key in (x_name, y_name, "holes", "geom_type"):
            continue
        if isinstance(val, np.ndarray) and len(val) != n_proj:
            mismatched[key] = val

    if not mismatched:
        return arr_dict

    is_nan = np.isnan(px)
    const_cols = {}
    remaining = {}
    for key, val in mismatched.items():
        is_const, const_val = _is_constant_values(val)
        if is_const:
            const_cols[key] = (val.dtype, const_val)
            arr_dict[key] = _fill_constant(val.dtype, const_val, n_proj, is_nan)
        else:
            remaining[key] = val

    if not remaining:
        return arr_dict

    if orig_geom.geom_type == "LineString":
        subgeoms = [orig_geom]
    elif orig_geom.geom_type == "MultiLineString":
        subgeoms = list(orig_geom.geoms)
    else:
        return arr_dict

    expected_len = sum(len(g.coords) for g in subgeoms) + max(len(subgeoms) - 1, 0)
    if not all(len(val) == expected_len for val in remaining.values()):
        return arr_dict

    projected_line = _project_line_with_samples(orig_geom, crs, proj)
    if projected_line is None:
        return arr_dict

    new_xs, new_ys, samples = projected_line
    new_n = len(new_xs)
    new_is_nan = np.isnan(new_xs)

    # Re-apply constant columns to match the segment-projected vertex count.
    for key, (col_dtype, const_val) in const_cols.items():
        arr_dict[key] = _fill_constant(col_dtype, const_val, new_n, new_is_nan)

    for key, val in remaining.items():
        sub_slices = []
        offset = 0
        for g in subgeoms:
            g_len = len(g.coords)
            sub_slices.append(val[offset : offset + g_len])
            offset += g_len + 1
        arr_dict[key] = _interpolate_column(val, new_n, sub_slices, samples)

    arr_dict[x_name] = new_xs
    arr_dict[y_name] = new_ys
    return arr_dict


class _project_operation(Operation):
    """Baseclass for projection operations, projecting elements from their
    source coordinate reference system to the supplied projection.
    """

    projection = param.ClassSelector(
        default=ccrs.GOOGLE_MERCATOR,
        class_=ccrs.Projection,
        instantiate=False,
        doc="Projection the shape type is projected to.",
    )

    # Defines the types of elements supported by the operation
    supported_types = []

    def _process(self, element, key=None):
        return element.map(self._process_element, self.supported_types)


class project_path(_project_operation):
    """Projects Polygons and Path Elements from their source coordinate
    reference system to the supplied projection.
    """

    supported_types = [Polygons, Path, Contours, EdgePaths]

    def _process_element(self, element):
        if not bool(element):
            return element.clone(crs=self.p.projection)

        crs = element.crs
        proj = self.p.projection
        if (
            isinstance(crs, ccrs.PlateCarree)
            and not isinstance(proj, ccrs.PlateCarree)
            and _central_longitude(crs) != 0
        ):
            element = self.instance(projection=ccrs.PlateCarree())(element)

        if isinstance(proj, ccrs.CRS) and not isinstance(proj, ccrs.Projection):
            raise ValueError(
                "invalid transform:"
                " Spherical contouring is not supported - "
                " consider using PlateCarree/RotatedPole."
            )

        if isinstance(element, Polygons):
            geoms = polygons_to_geom_dicts(element, skip_invalid=False)
        else:
            geoms = path_to_geom_dicts(element, skip_invalid=False)

        projected = []
        orig_geoms = []
        for path in geoms:
            geom = path["geometry"]

            # Ensure minimum area for polygons (precision issues cause errors)
            if isinstance(geom, Polygon) and geom.area < 1e-15:
                continue
            elif isinstance(geom, MultiPolygon):
                polys = [g for g in geom.geoms if g.area > 1e-15]
                if not polys:
                    continue
                geom = MultiPolygon(polys)
            elif not geom or isinstance(geom, GeometryCollection):
                continue

            proj_geom = proj.project_geometry(geom, crs)

            # Attempt to fix geometry without being noisy about it
            logger = logging.getLogger()
            try:
                prev = logger.level
                logger.setLevel(logging.ERROR)
                if not proj_geom.is_valid:
                    proj_geom = _make_valid(geom, proj_geom, crs)
                    if not proj_geom.is_valid:
                        proj_geom = proj.project_geometry(geom.buffer(0), crs)
            except Exception:
                continue
            finally:
                logger.setLevel(prev)
            if (
                proj_geom.geom_type in ["GeometryCollection", "MultiPolygon"]
                and len(proj_geom.geoms) == 0
            ):
                continue
            data = dict(path, geometry=proj_geom)
            if "holes" in data:
                data.pop("holes")
            projected.append(data)
            orig_geoms.append(geom)

        if len(geoms) and len(projected) == 0:
            element_name = type(element).__name__
            crs_name = type(crs).__name__
            proj_name = type(proj).__name__
            self.param.warning(
                f"While projecting a {element_name} element from a {crs_name} coordinate "
                f"reference system (crs) to a {proj_name} projection none of "
                "the projected paths were contained within the bounds "
                "specified by the projection. Ensure you have specified "
                "the correct coordinate system for your data."
            )

        # Try casting back to original types
        if element.interface is GeoPandasInterface:
            import geopandas as gpd

            projected = gpd.GeoDataFrame(projected, columns=element.data.columns)
        elif element.interface is MultiInterface:
            x, y = element.kdims
            item = element.data[0] if element.data else None
            if item is None or (isinstance(item, dict) and "geometry" in item):
                return element.clone(projected, crs=self.p.projection)
            aligned = []
            for orig_geom, p in zip(orig_geoms, projected):
                arr_dict = geom_dict_to_array_dict(p, [x.name, y.name])
                if "holes" not in arr_dict:
                    arr_dict = _align_projected_path(
                        orig_geom, arr_dict, x.name, y.name, crs, proj
                    )
                aligned.append(arr_dict)
            projected = aligned
            if any("holes" in p for p in projected):
                pass
            elif pd and isinstance(item, pd.DataFrame):
                projected = [pd.DataFrame(p, columns=item.columns) for p in projected]
            elif isinstance(item, np.ndarray):
                projected = [
                    np.column_stack([p[d.name] for d in element.dimensions()]) for p in projected
                ]
        return element.clone(projected, crs=self.p.projection)


class project_shape(_project_operation):
    """Projects Shape Element from the source coordinate reference system
    to the supplied projection.
    """

    supported_types = [Shape]

    def _process_element(self, element):
        if not len(element):
            return element.clone(crs=self.p.projection)
        geom = element.geom()
        if isinstance(geom, (MultiPolygon, Polygon)):
            obj = Polygons([geom])
        else:
            obj = Path([geom])
        geom = project_path(obj, projection=self.p.projection).geom()
        return element.clone(geom, crs=self.p.projection)


class project_points(_project_operation):
    supported_types = [Points, Nodes, HexTiles, Labels]

    def _process_element(self, element):
        if not len(element):
            return element.clone(crs=self.p.projection)
        xdim, ydim = element.dimensions()[:2]
        xs, ys = (element.dimension_values(i) for i in range(2))
        coordinates = self.p.projection.transform_points(
            element.crs, np.asarray(xs), np.asarray(ys)
        )
        mask = np.isfinite(coordinates[:, 0])
        dims = [d for d in element.dimensions() if d not in (xdim, ydim)]
        new_data = {k: v[mask] for k, v in element.columns(dims).items()}
        new_data[xdim.name] = coordinates[mask, 0]
        new_data[ydim.name] = coordinates[mask, 1]

        if len(new_data[xdim.name]) == 0:
            element_name = type(element).__name__
            crs_name = type(element.crs).__name__
            proj_name = type(self.p.projection).__name__
            self.param.warning(
                f"While projecting a {element_name} element from a {crs_name} coordinate "
                f"reference system (crs) to a {proj_name} projection none of "
                "the projected paths were contained within the bounds "
                "specified by the projection. Ensure you have specified "
                "the correct coordinate system for your data."
            )

        return element.clone(
            tuple(new_data[d.name] for d in element.dimensions()), crs=self.p.projection
        )


class project_geom(_project_operation):
    supported_types = [Rectangles, Segments]

    def _process_element(self, element):
        x0d, y0d, x1d, y1d = element.kdims
        x0, y0, x1, y1 = (element.dimension_values(i) for i in range(4))
        p1 = self.p.projection.transform_points(element.crs, x0, y0)
        p2 = self.p.projection.transform_points(element.crs, x1, y1)
        mask = np.isfinite(p1[:, 0]) & np.isfinite(p2[:, 0])
        new_data = {k: v[mask] for k, v in element.columns(element.vdims).items()}
        new_data[x0d.name] = p1[mask, 0]
        new_data[y0d.name] = p1[mask, 1]
        new_data[x1d.name] = p2[mask, 0]
        new_data[y1d.name] = p2[mask, 1]

        if len(new_data[x0d.name]) == 0:
            element_name = type(element).__name__
            crs_name = type(element.crs).__name__
            proj_name = type(self.p.projection).__name__
            self.param.warning(
                f"While projecting a {element_name} element from a {crs_name} coordinate "
                f"reference system (crs) to a {proj_name} projection none of "
                "the projected paths were contained within the bounds "
                "specified by the projection. Ensure you have specified "
                "the correct coordinate system for your data."
            )

        return element.clone(
            tuple(new_data[d.name] for d in element.dimensions()), crs=self.p.projection
        )


class project_vectorfield(_project_operation):
    supported_types = [VectorField]

    def _calc_angles(self, ut, vt):
        # mathematical convention; follows matplotlib
        return np.arctan2(vt, ut)

    def _process_element(self, element):
        if not len(element):
            return element.clone(crs=self.p.projection)

        xdim, ydim, adim, mdim = element.dimensions()[:4]
        xs, ys, ang, ms = (element.dimension_values(i) for i in range(4))
        coordinates = self.p.projection.transform_points(element.crs, xs, ys)
        mask = np.isfinite(coordinates[:, 0])
        new_data = {k: v[mask] for k, v in element.columns().items()}
        new_data[xdim.name] = coordinates[mask, 0]
        new_data[ydim.name] = coordinates[mask, 1]
        datatype = [element.interface.datatype] + element.datatype
        us = np.cos(ang) * ms
        vs = np.sin(ang) * ms
        ut, vt = self.p.projection.transform_vectors(element.crs, xs, ys, us, vs)
        with np.errstate(divide="ignore", invalid="ignore"):
            angle = self._calc_angles(ut, vt)
        mag = np.hypot(ut, vt)

        new_data[adim.name] = angle[mask]
        new_data[mdim.name] = mag[mask]

        if len(new_data[xdim.name]) == 0:
            self.param.warning(
                f"While projecting a {type(element).__name__} element from "
                f"a {type(element.crs).__name__} coordinate reference system (crs) "
                f"to a {type(self.p.projection).__name__} projection none of "
                "the projected paths were contained within the bounds "
                "specified by the projection. Ensure you have specified "
                "the correct coordinate system for your data."
            )

        return element.clone(
            tuple(new_data[d.name] for d in element.dimensions()),
            crs=self.p.projection,
            datatype=datatype,
        )


class project_windbarbs(project_vectorfield):
    supported_types = [WindBarbs]


class project_graph(_project_operation):
    supported_types = [Graph]

    def _process_element(self, element):
        proj = self.p.projection
        nodes = project_points(element.nodes, projection=proj)
        data = (element.data, nodes)
        if element._edgepaths:
            data = data + (project_path(element.edgepaths, projection=proj),)
        return element.clone(data, crs=proj)


class project_quadmesh(_project_operation):
    supported_types = [QuadMesh]

    def _process_element(self, element):
        proj = self.p.projection
        irregular = any(element.interface.irregular(element, kd) for kd in element.kdims)

        zs = element.dimension_values(2, flat=False)
        if irregular:
            X, Y = (
                np.asarray(element.interface.coords(element, kd, expanded=True, edges=False))
                for kd in element.kdims
            )
        else:
            X = element.interface.coords(element, 0, True, True, False)
            if np.all(X[0, 1:] < X[0, :-1]):
                X = X[:, ::-1]
            Y = element.interface.coords(element, 1, True, True, False)
            if np.all(Y[1:, 0] < Y[:-1, 0]):
                Y = Y[::-1, :]

        if X.shape != zs.shape:
            X = X[:-1] + np.diff(X, axis=0) / 2.0
            X = X[:, :-1] + (np.diff(X, axis=1) / 2.0)
        if Y.shape != zs.shape:
            Y = Y[:-1] + np.diff(Y, axis=0) / 2.0
            Y = Y[:, :-1] + (np.diff(Y, axis=1) / 2.0)

        coords = proj.transform_points(element.crs, X, Y)
        PX, PY = coords[..., 0], coords[..., 1]

        # Mask quads which are wrapping around the x-axis
        wrap_proj_types = (
            ccrs._RectangularProjection,
            ccrs._WarpedRectangularProjection,
            ccrs.InterruptedGoodeHomolosine,
            ccrs.Mercator,
        )

        if isinstance(proj, wrap_proj_types):
            with np.errstate(invalid="ignore"):
                edge_lengths = np.hypot(np.diff(PX, axis=1), np.diff(PY, axis=1))
                to_mask = (
                    edge_lengths >= abs(proj.x_limits[1] - proj.x_limits[0]) / 2
                ) | np.isnan(edge_lengths)
            if np.any(to_mask):
                mask = np.zeros(zs.shape, dtype=np.bool_)
                mask[:, 1:][to_mask] = True
                mask[:, 2:][to_mask[:, :-1]] = True
                mask[:, :-1][to_mask] = True
                mask[:, :-2][to_mask[:, 1:]] = True
                mask[1:, 1:][to_mask[:-1]] = True
                mask[1:, :-1][to_mask[:-1]] = True
                mask[:-1, 1:][to_mask[1:]] = True
                mask[:-1, :-1][to_mask[1:]] = True
                zs = np.where(mask, np.nan, zs)  # copies to not overwrite source

        params = get_param_values(element)
        return element.clone((PX, PY, zs), crs=self.p.projection, **params)


class project_image(_project_operation):
    """Projects an geoviews Image to the specified projection,
    returning a regular HoloViews Image type. Works by
    regridding the data along projected bounds. Only supports
    rectangular projections. If mask_extrapolated, will
    additionally wrap longitudes from 0:360 to -180:180
    if the source coordinate is cylindrical.
    """

    fast = param.Boolean(
        default=False,
        doc="""
        Whether to enable fast reprojection with (much) better
        performance but poorer handling in polar regions.""",
    )

    width = param.Integer(
        default=None,
        doc="Width of the reprojectd Image",
    )

    height = param.Integer(
        default=None,
        doc="Height of the reprojected Image",
    )

    link_inputs = param.Boolean(
        default=True,
        doc="""
        By default, the link_inputs parameter is set to True so that
        when applying project_image, backends that support linked streams
        update RangeXY streams on the inputs of the operation.""",
    )

    mask_extrapolated = param.Boolean(
        default=True,
        doc="""
        Assume that the source coordinate is rectilinear and so mask
        the resulting target grid values which lie outside the source
        grid domain.""",
    )

    supported_types = [Image, RGB]

    def _process(self, img, key=None):
        from cartopy.img_transform import warp_array

        if self.p.fast:
            return self._fast_process(img, key)

        proj = self.p.projection
        x0, x1 = img.range(0, dimension_range=False)
        y0, y1 = img.range(1, dimension_range=False)
        yn, xn = img.interface.shape(img, gridded=True)[:2]
        (px0, py0, px1, py1) = project_extents((x0, y0, x1, y1), img.crs, proj)

        # Some bug in cartopy is causing zero values
        eps = sys.float_info.epsilon
        src_extent = tuple(
            e + v if e == 0 else e for e, v in zip((x0, x1, y0, y1), (eps, -eps, eps, -eps))
        )
        tgt_extent = (px0, px1, py0, py1)

        if img.crs == proj and np.isclose(src_extent, tgt_extent).all():
            return img

        arrays = []
        for vd in img.vdims:
            arr = img.dimension_values(vd, flat=False)
            if arr.size:
                if self.p.mask_extrapolated:
                    src_extent = (
                        *wrap_cylindrical_projection_lons(img.crs, src_extent[0], src_extent[1]),
                        src_extent[2],
                        src_extent[3],
                    )
                projected, _ = warp_array(
                    arr,
                    proj,
                    img.crs,
                    (xn, yn),
                    src_extent,
                    tgt_extent,
                    mask_extrapolated=self.p.mask_extrapolated,
                )
            else:
                projected = arr
            arrays.append(projected)

        if xn == 0 or yn == 0:
            return img.clone([], bounds=tgt_extent, crs=proj)

        xunit = ((tgt_extent[1] - tgt_extent[0]) / float(xn)) / 2.0
        yunit = ((tgt_extent[3] - tgt_extent[2]) / float(yn)) / 2.0
        xs = np.linspace(tgt_extent[0] + xunit, tgt_extent[1] - xunit, xn)
        ys = np.linspace(tgt_extent[2] + yunit, tgt_extent[3] - yunit, yn)
        return img.clone(
            (xs, ys) + tuple(arrays),
            bounds=None,
            kdims=img.kdims,
            vdims=img.vdims,
            crs=proj,
            xdensity=None,
            ydensity=None,
        )

    def _fast_process(self, element, key=None):
        from cartopy.img_transform import _determine_bounds

        # Project coordinates
        proj = self.p.projection
        if proj == element.crs:
            return element

        h, w = element.interface.shape(element, gridded=True)[:2]
        xs = element.dimension_values(0)
        ys = element.dimension_values(1)
        if isinstance(element, RGB):
            rgb = element.rgb
            array = np.dstack([np.flipud(rgb.dimension_values(d, flat=False)) for d in rgb.vdims])
        else:
            array = element.dimension_values(2, flat=False)

        (x0, y0, x1, y1) = element.bounds.lbrt()
        width = int(w) if self.p.width is None else self.p.width
        height = int(h) if self.p.height is None else self.p.height

        bounds = _determine_bounds(xs, ys, element.crs)
        yb = bounds["y"]
        resampled = []
        xvalues = []
        for xb in bounds["x"]:
            px0, py0, px1, py1 = project_extents((xb[0], yb[0], xb[1], yb[1]), element.crs, proj)
            if len(bounds["x"]) > 1:
                xfraction = (xb[1] - xb[0]) / (x1 - x0)
                fraction_width = int(width * xfraction)
            else:
                fraction_width = width
            xs = np.linspace(px0, px1, fraction_width)
            ys = np.linspace(py0, py1, height)
            cxs, cys = cartesian_product([xs, ys])

            pxs, pys, _ = element.crs.transform_points(proj, np.asarray(cxs), np.asarray(cys)).T
            icxs = (((pxs - x0) / (x1 - x0)) * w).astype(int)
            icys = (((pys - y0) / (y1 - y0)) * h).astype(int)
            xvalues.append(xs)

            icxs[icxs < 0] = 0
            icys[icys < 0] = 0
            icxs[icxs >= w] = w - 1
            icys[icys >= h] = h - 1
            resampled_arr = array[icys, icxs]
            if isinstance(element, RGB):
                nvdims = len(element.vdims)
                resampled_arr = resampled_arr.reshape((fraction_width, height, nvdims)).transpose(
                    [1, 0, 2]
                )
            else:
                resampled_arr = resampled_arr.reshape((fraction_width, height)).T
            resampled.append(resampled_arr)
        xs = np.concatenate(xvalues[::-1])
        resampled = np.hstack(resampled[::-1])
        datatypes = [element.interface.datatype, "xarray", "grid"]
        data = (xs, ys)
        for i in range(len(element.vdims)):
            if resampled.ndim > 2:
                data = data + (resampled[::-1, :, i],)
            else:
                data = data + (resampled,)
        return element.clone(data, crs=proj, bounds=None, datatype=datatypes)


class project(Operation):
    """Projects GeoViews Element types to the specified projection."""

    projection = param.ClassSelector(
        default=ccrs.GOOGLE_MERCATOR,
        class_=ccrs.Projection,
        instantiate=False,
        doc="Projection the image type is projected to.",
    )

    _operations = [
        project_path,
        project_image,
        project_shape,
        project_graph,
        project_quadmesh,
        project_points,
        project_vectorfield,
        project_windbarbs,
        project_geom,
    ]

    def _process(self, element, key=None):
        for op in self._operations:
            element = element.map(op.instance(projection=self.p.projection), op.supported_types)
        return element
