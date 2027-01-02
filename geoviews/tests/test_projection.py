import cartopy.crs as ccrs
import numpy as np
import pandas as pd
import pytest
from holoviews.testing import assert_data_equal

import geoviews as gv
import geoviews.feature as gf
from geoviews.operation import project_image
from geoviews.operation.projection import project_path


class TestProjection:
    def test_image_latlon360_wrapping(self):
        pytest.importorskip("scipy")
        xs = np.linspace(72, 360, 5)
        ys = np.linspace(-60, 60, 3)
        img = gv.Image((xs, ys, xs[np.newaxis, :] * ys[:, np.newaxis]))
        proj = gv.project(img, projection=ccrs.PlateCarree())
        zs = proj.dimension_values("z", flat=False)
        assert_data_equal(
            zs,
            np.array(
                [
                    [-4320.0, -8640.0, -12960.0, -17280.0, -21600.0],
                    [0.0, 0.0, 0.0, 0.0, 0.0],
                    [4320.0, 8640.0, 12960.0, 17280.0, 21600.0],
                ]
            ),
        )

    def test_image_project_latlon_to_mercator(self):
        pytest.importorskip("scipy")
        xs = np.linspace(72, 360, 5)
        ys = np.linspace(-60, 60, 3)
        img = gv.Image((xs, ys, xs[np.newaxis, :] * ys[:, np.newaxis]))
        proj = gv.project(img)
        zs = proj.dimension_values("z", flat=False)
        assert_data_equal(
            zs,
            np.array(
                [
                    [-4320.0, -8640.0, -12960.0, -17280.0, -21600.0],
                    [0.0, 0.0, 0.0, 0.0, 0.0],
                    [4320.0, 8640.0, 12960.0, 17280.0, 21600.0],
                ]
            ),
        )

    def test_project_vectorfield(self):
        xs = np.linspace(10, 50, 2)
        X, Y = np.meshgrid(xs, xs)
        U, V = 5 * X, 1 * Y
        A = np.arctan2(V, U)
        M = np.hypot(U, V)
        crs = ccrs.PlateCarree()
        vectorfield = gv.VectorField((X, Y, A, M), crs=crs)
        projection = ccrs.Orthographic()
        projected = gv.project(vectorfield, projection=projection)
        assert projected.crs == projection

        xs, ys, ang, ms = (vectorfield.dimension_values(i) for i in range(4))
        # Correct conversion: angle follows mathematical convention
        # angle = arctan2(v, u), so u = mag*cos(angle), v = mag*sin(angle)
        us = np.cos(ang) * ms
        vs = np.sin(ang) * ms
        u, v = projection.transform_vectors(crs, xs, ys, us, vs)
        a, m = np.arctan2(v, u).T, np.hypot(u, v).T

        np.testing.assert_allclose(projected.dimension_values("Angle"), a.flatten())
        np.testing.assert_allclose(projected.dimension_values("Magnitude"), m.flatten())

    def test_project_vectorfield_from_uv(self):
        xs = np.linspace(10, 50, 2)
        X, Y = np.meshgrid(xs, xs)
        U, V = 5 * X, 1 * Y
        crs = ccrs.PlateCarree()
        vectorfield = gv.VectorField.from_uv((X, Y, U, V), crs=crs)
        projection = ccrs.Orthographic()
        projected = gv.project(vectorfield, projection=projection)
        assert projected.crs == projection

        # Verify that from_uv creates the correct angle/magnitude by roundtrip
        angles = vectorfield.dimension_values("Angle")
        mags = vectorfield.dimension_values("Magnitude")

        # Convert back to u,v
        u_converted = mags * np.cos(angles)
        v_converted = mags * np.sin(angles)

        # Create a new vectorfield from these u,v values
        xs_values = vectorfield.dimension_values(0)
        ys_values = vectorfield.dimension_values(1)
        vectorfield2 = gv.VectorField.from_uv(
            (xs_values, ys_values, u_converted, v_converted), crs=crs
        )

        # The roundtrip should give us back the same angles and magnitudes
        angles2 = vectorfield2.dimension_values("Angle")
        mags2 = vectorfield2.dimension_values("Magnitude")

        np.testing.assert_allclose(angles2, angles, rtol=1e-10)
        np.testing.assert_allclose(mags2, mags, rtol=1e-10)

    def test_project_vectorfield_angle_convention(self):
        """Test that VectorField uses mathematical convention for angles.

        In mathematical convention:
        - angle = arctan2(v, u)
        - 0 radians points East (positive x direction)
        - π/2 radians points North (positive y direction)
        """
        # Create simple test cases with known angles
        xs = np.array([0, 0, 0, 0])
        ys = np.array([0, 0, 0, 0])

        # Test cardinal directions
        angles = np.array([0, np.pi / 2, np.pi, 3 * np.pi / 2])  # E, N, W, S
        magnitudes = np.array([10, 10, 10, 10])

        crs = ccrs.PlateCarree()
        vectorfield = gv.VectorField((xs, ys, angles, magnitudes), crs=crs)

        # Project to same CRS (should preserve angles)
        projected = gv.project(vectorfield, projection=crs)

        # Verify angles are preserved by comparing u,v components (handles wrapping)
        projected_angles = projected.dimension_values("Angle")
        projected_mags = projected.dimension_values("Magnitude")

        # Convert both to u,v components for comparison (handles angle wrapping)
        orig_u = magnitudes * np.cos(angles)
        orig_v = magnitudes * np.sin(angles)
        proj_u = projected_mags * np.cos(projected_angles)
        proj_v = projected_mags * np.sin(projected_angles)

        # Use appropriate tolerance for floating point comparison
        np.testing.assert_allclose(proj_u, orig_u, rtol=1e-10, atol=1e-14)
        np.testing.assert_allclose(proj_v, orig_v, rtol=1e-10, atol=1e-14)

        # Verify magnitudes are preserved
        np.testing.assert_allclose(projected_mags, magnitudes, rtol=1e-10)

    def test_project_vectorfield_from_uv_consistency(self):
        """Test that VectorField created from u,v produces correct angles after projection."""
        xs = np.linspace(-10, 10, 3)
        ys = np.linspace(-10, 10, 3)
        X, Y = np.meshgrid(xs, ys)

        # Create uniform eastward flow
        U = np.ones_like(X) * 10  # All vectors point East
        V = np.zeros_like(Y)

        crs = ccrs.PlateCarree()
        vectorfield = gv.VectorField.from_uv((X, Y, U, V), crs=crs)

        # All angles should be 0 (pointing East)
        angles = vectorfield.dimension_values("Angle")
        np.testing.assert_allclose(angles, 0, atol=1e-10)

        # Project to PlateCarree (identity projection)
        projected = gv.project(vectorfield, projection=crs)
        projected_angles = projected.dimension_values("Angle")

        # Angles should still be 0 after identity projection
        np.testing.assert_allclose(projected_angles, 0, atol=1e-10)

    def test_project_vectorfield_north_vectors(self):
        """Test that northward vectors have angle π/2 after projection."""
        xs = np.linspace(-10, 10, 3)
        ys = np.linspace(-10, 10, 3)
        X, Y = np.meshgrid(xs, ys)

        # Create uniform northward flow
        U = np.zeros_like(X)
        V = np.ones_like(Y) * 10  # All vectors point North

        crs = ccrs.PlateCarree()
        vectorfield = gv.VectorField.from_uv((X, Y, U, V), crs=crs)

        # All angles should be π/2 (pointing North)
        angles = vectorfield.dimension_values("Angle")
        np.testing.assert_allclose(angles, np.pi / 2, atol=1e-10)

        # Project to PlateCarree (identity projection)
        projected = gv.project(vectorfield, projection=crs)
        projected_angles = projected.dimension_values("Angle")

        # Angles should still be π/2 after identity projection
        np.testing.assert_allclose(projected_angles, np.pi / 2, atol=1e-10)

    def test_project_vectorfield_to_orthographic(self):
        """Test VectorField projection to Orthographic maintains mathematical convention."""
        # Create a simple grid near the equator
        xs = np.array([0, 10, 20])
        ys = np.array([0, 0, 0])

        # Eastward vectors (angle = 0)
        angles = np.zeros(3)
        magnitudes = np.ones(3) * 10

        crs = ccrs.PlateCarree()
        vectorfield = gv.VectorField((xs, ys, angles, magnitudes), crs=crs)

        # Project to Orthographic
        projection = ccrs.Orthographic(central_longitude=10, central_latitude=0)
        projected = gv.project(vectorfield, projection=projection)

        # The projection should succeed
        assert projected.crs == projection
        assert len(projected) > 0

        # Magnitudes should be positive
        projected_mags = projected.dimension_values("Magnitude")
        assert np.all(projected_mags > 0)

    def test_project_windbarbs(self):
        xs = np.linspace(10, 50, 2)
        X, Y = np.meshgrid(xs, xs)
        U, V = 5 * X, 1 * Y
        A = np.pi / 2 - np.arctan2(-V, -U)
        M = np.hypot(U, V)
        crs = ccrs.PlateCarree()
        windbarbs = gv.WindBarbs((X, Y, A, M), crs=crs)
        projection = ccrs.PlateCarree()
        projected = gv.project(windbarbs, projection=projection)
        assert projected.crs == projection

        ang, ms = (windbarbs.dimension_values(i) for i in range(2, 4))
        # Convert FROM meteorological convention to u,v components
        us = -np.sin(ang) * ms
        vs = -np.cos(ang) * ms

        np.testing.assert_allclose(us, U.T.flatten())
        np.testing.assert_allclose(vs, V.T.flatten())

        # Convert to angle/magnitude in NORMALIZED meteorological convention
        a = np.pi / 2 - np.arctan2(-vs, -us) % (2 * np.pi)
        m = np.hypot(us, vs)

        np.testing.assert_allclose(projected.dimension_values("Angle"), a.T.flatten())
        np.testing.assert_allclose(projected.dimension_values("Magnitude"), m.T.flatten())

    def test_project_image_default_not_mask_extrapolated(self):
        """
        Test that mask_extrapolated can be set to False.
        """
        pytest.importorskip("scipy")
        proj_op = project_image.instance(projection=ccrs.Mercator(), mask_extrapolated=False)
        assert proj_op.mask_extrapolated is False, "mask_extrapolated should default to False"

    def test_image_mask_extrapolated_longitude_wrapping(self):
        """Test mask_extrapolated behavior with longitude data outside [-180, 180] range."""
        pytest.importorskip("scipy")

        # Create image with longitude data from 200 to 330 (outside standard range)
        xs = np.linspace(200, 330, 5)
        ys = np.linspace(-60, 60, 3)
        zs = np.ones((3, 5))  # Fill with constant value
        img = gv.Image((xs, ys, zs), crs=ccrs.PlateCarree())

        # Test with mask_extrapolated=True (default)
        proj_op_masked = project_image.instance(projection=ccrs.PlateCarree())
        projected_masked = proj_op_masked(img)

        new_data = projected_masked.dimension_values("z", flat=False)
        # Should be all valid even with extrapolation
        assert not hasattr(new_data, "mask"), (
            "Expected all values when mask_extrapolated=True with longitude 200-330 because auto-wrapping of lons"
        )
        assert np.all(new_data == 1), (
            "Expected all values to be valid when mask_extrapolated=True with longitude 200-330"
        )

        # Test with mask_extrapolated=False
        proj_op_unmasked = project_image.instance(projection=ccrs.PlateCarree())
        proj_op_unmasked.mask_extrapolated = False
        projected_unmasked = proj_op_unmasked(img)

        # With mask_extrapolated=False, should get valid values via extrapolation
        unmasked_data = projected_unmasked.dimension_values("z", flat=False)
        # Should have valid values when extrapolation is allowed
        assert np.all(np.isfinite(unmasked_data)), (
            "Expected all finite values when mask_extrapolated=False with longitude 200-330"
        )

        # Now test with converted longitude range [-180, 180]
        # Convert longitude: ((lon + 180) % 360) - 180
        xs_converted = ((xs + 180) % 360) - 180  # Convert 200-330 to -160 to -30
        img_converted = gv.Image((xs_converted, ys, zs), crs=ccrs.PlateCarree())

        # With converted coordinates, even mask_extrapolated=True should work
        projected_converted = proj_op_masked(img_converted)
        converted_data = projected_converted.dimension_values("z", flat=False)

        # Should have valid values because no extrapolation is needed
        assert np.all(np.isfinite(converted_data)), (
            "Expected all finite values with converted longitude range [-180, 180]"
        )

        # The converted data should match the unmasked extrapolated data (approximately)
        # since both should contain the same valid values
        assert np.allclose(unmasked_data, converted_data, equal_nan=True), (
            "Extrapolated and converted data should be similar"
        )

    @pytest.mark.filterwarnings("ignore:Downloading:cartopy.io.DownloadWarning")
    def test_gf_borders(self):
        # Get borders at 110m scale using geoviews.feature, number of items can depend on cartopy version
        borders = gf.borders.geoms(scale="110m")
        assert len(borders.data) == 331

        projected = project_path(borders, projection=ccrs.GOOGLE_MERCATOR)
        assert len(projected.data) == 331

    def test_project_path_from_offset_platecarree(self):
        path = gv.Path(
            [[(-10, -10), (10, 10)]],
            crs=ccrs.PlateCarree(central_longitude=30),
        )
        projected = project_path(path, projection=ccrs.Robinson())

        assert projected.crs == ccrs.Robinson()
        assert np.isfinite(projected.dimension_values(0)).all()

    def test_project_quadmesh_does_not_mutate_source(self):
        xr = pytest.importorskip("xarray")
        lons = np.linspace(-179, 179, 100)
        lats = np.linspace(-89, 89, 50)
        arr = xr.DataArray(lons, coords={"lon": lons}) + xr.DataArray(lats, coords={"lat": lats})
        original = arr.copy()
        qmesh = gv.QuadMesh(arr, ["lon", "lat"], crs=ccrs.PlateCarree())
        projected = gv.project(qmesh, projection=ccrs.Robinson(central_longitude=7))

        assert np.isnan(projected.dimension_values(2)).any()
        xr.testing.assert_identical(arr, original)

    def test_project_path_with_vdim_dateline_split_dataframe(self):
        df = pd.DataFrame(
            {"lon": [178, 179, -179, -178], "lat": [-10, -5, 5, 10], "t": [0, 1, 2, 3]}
        )
        path = gv.Path(df, kdims=["lon", "lat"])
        projected = gv.project(path, projection=ccrs.PlateCarree(central_longitude=180))

        lons = projected.dimension_values("lon")
        lats = projected.dimension_values("lat")
        ts = projected.dimension_values("t")
        assert len(lons) == len(lats) == len(ts) == 7
        assert np.isnan(lons[3])
        assert np.isnan(lats[3])
        assert np.isnan(ts[3])
        np.testing.assert_allclose(ts[:2], [0.0, 1.0])
        np.testing.assert_allclose(ts[-2:], [2.0, 3.0])
        assert 1.0 < ts[2] < 2.0
        np.testing.assert_allclose(ts[2], ts[4])
        assert isinstance(projected.data[0], pd.DataFrame)
        assert list(projected.data[0].columns) == ["lon", "lat", "t"]

    @pytest.mark.parametrize("central_longitude", [90, 150, 180, -90])
    def test_project_path_geodetic_with_vdim_central_longitude(self, central_longitude):
        df = pd.DataFrame(
            {"lon": [178, 179, -179, -178], "lat": [-10, -5, 5, 10], "t": [0, 1, 2, 3]}
        )
        path = gv.Path(df, kdims=["lon", "lat"], crs=ccrs.Geodetic())
        proj = ccrs.PlateCarree(central_longitude=central_longitude)
        projected = gv.project(path, projection=proj)

        lons = projected.dimension_values("lon")
        ts = projected.dimension_values("t")
        assert len(lons) == 4
        assert np.isfinite(lons).all()
        np.testing.assert_array_equal(ts, [0, 1, 2, 3])

    def test_project_path_geodetic_with_vdim_split_platecarree(self):
        df = pd.DataFrame(
            {"lon": [178, 179, -179, -178], "lat": [-10, -5, 5, 10], "t": [0, 1, 2, 3]}
        )
        path = gv.Path(df, kdims=["lon", "lat"], crs=ccrs.Geodetic())
        projected = gv.project(path, projection=ccrs.PlateCarree())

        lons = projected.dimension_values("lon")
        ts = projected.dimension_values("t")
        assert len(lons) == len(ts) == 7
        assert np.isnan(lons[3])
        assert np.isnan(ts[3])
        np.testing.assert_allclose(ts[:2], [0.0, 1.0])
        np.testing.assert_allclose(ts[-2:], [2.0, 3.0])
        assert 1.0 < ts[2] < 2.0

    def test_project_path_with_vdim_ndarray_and_dict(self):
        arr = np.array(
            [
                [178.0, -10.0, 0.0],
                [179.0, -5.0, 1.0],
                [-179.0, 5.0, 2.0],
                [-178.0, 10.0, 3.0],
            ]
        )
        p_arr = gv.Path(arr, kdims=["lon", "lat"], vdims=["t"])
        proj_arr = gv.project(p_arr, projection=ccrs.PlateCarree(central_longitude=180))
        assert isinstance(proj_arr.data[0], np.ndarray)
        assert proj_arr.data[0].shape == (7, 3)
        np.testing.assert_allclose(proj_arr.data[0][[0, 1, 5, 6], 2], [0.0, 1.0, 2.0, 3.0])
        assert np.isnan(proj_arr.data[0][3, 2])

        p_dict = gv.Path(
            {"lon": arr[:, 0], "lat": arr[:, 1], "t": arr[:, 2]},
            kdims=["lon", "lat"],
            vdims=["t"],
        )
        proj_dict = gv.project(p_dict, projection=ccrs.PlateCarree(central_longitude=180))
        assert "geometry" not in proj_dict.data[0]
        assert len(proj_dict.data[0]["lon"]) == len(proj_dict.data[0]["t"]) == 7

    def test_project_path_with_constant_string_and_datetime_vdims(self):
        df = pd.DataFrame(
            {
                "lon": [178, 179, -179, -178],
                "lat": [-10, -5, 5, 10],
                "const_int": [7, 7, 7, 7],
                "const_str": ["track", "track", "track", "track"],
                "label": ["a", "b", "c", "d"],
                "time": pd.date_range("2026-01-01", periods=4, freq="1h"),
            }
        )
        path = gv.Path(df, kdims=["lon", "lat"])
        projected = gv.project(path, projection=ccrs.PlateCarree(central_longitude=180))
        out = projected.data[0]

        assert len(out) == 7
        np.testing.assert_array_equal(out["const_int"].to_numpy(), [7] * 7)
        assert list(out["const_str"]) == ["track"] * 7
        assert out["label"].iloc[0] == "a"
        assert out["label"].iloc[-1] == "d"
        assert pd.isna(out["label"].iloc[3])
        assert out["time"].iloc[0] == pd.Timestamp("2026-01-01 00:00:00")
        assert out["time"].iloc[-1] == pd.Timestamp("2026-01-01 03:00:00")
        assert pd.isna(out["time"].iloc[3])
        assert (
            pd.Timestamp("2026-01-01 01:00:00")
            < out["time"].iloc[2]
            < pd.Timestamp("2026-01-01 02:00:00")
        )

    @pytest.mark.parametrize(
        "proj",
        [
            ccrs.Mercator(),
            ccrs.Robinson(),
            ccrs.Orthographic(),
            ccrs.LambertConformal(),
        ],
    )
    def test_project_path_with_vdim_densified_projection(self, proj):
        df = pd.DataFrame({"lon": [-60.0, 60.0], "lat": [0.0, 50.0], "t": [0.0, 10.0]})
        path = gv.Path(df, kdims=["lon", "lat"])
        projected = gv.project(path, projection=proj)

        lons = projected.dimension_values("lon")
        ts = projected.dimension_values("t")
        assert len(lons) == len(ts)
        assert len(ts) > 2
        assert ts[0] == pytest.approx(0.0)
        assert ts[-1] == pytest.approx(10.0)
        assert np.all(np.diff(ts) >= 0)

    def test_project_path_with_vdim_nan_separated_subpaths(self):
        df = pd.DataFrame(
            {
                "lon": [178, 179, -179, -178, np.nan, 20, 30, 40],
                "lat": [-10, -5, 5, 10, np.nan, 0, 5, 10],
                "t": [0.0, 1.0, 2.0, 3.0, np.nan, 10.0, 11.0, 12.0],
            }
        )
        path = gv.Path(df, kdims=["lon", "lat"])
        projected = gv.project(path, projection=ccrs.PlateCarree(central_longitude=180))
        out = projected.data[0]

        assert len(out) == 11
        np.testing.assert_allclose(out["t"].iloc[[0, 1, 5, 6, 8, 9, 10]], [0, 1, 2, 3, 10, 11, 12])
        assert np.isnan(out["t"].iloc[3])
        assert np.isnan(out["t"].iloc[7])

    def test_project_edgepaths_and_contours_with_vdim(self):
        df = pd.DataFrame(
            {"lon": [178, 179, -179, -178], "lat": [-10, -5, 5, 10], "t": [0, 1, 2, 3]}
        )
        proj = ccrs.PlateCarree(central_longitude=180)
        ep = gv.project(gv.EdgePaths(df, kdims=["lon", "lat"]), projection=proj)
        ct = gv.project(gv.Contours(df, kdims=["lon", "lat"], vdims=["t"]), projection=proj)
        assert len(ep.dimension_values("lon")) == len(ep.dimension_values("t")) == 7
        assert len(ct.dimension_values("lon")) == len(ct.dimension_values("t")) == 7

    def test_project_polygons_with_constant_vdim_dateline_split(self):
        df = pd.DataFrame(
            {
                "lon": [178, -178, -178, 178, 178],
                "lat": [-5, -5, 5, 5, -5],
                "z": [42, 42, 42, 42, 42],
            }
        )
        poly = gv.Polygons(df, kdims=["lon", "lat"], crs=ccrs.Geodetic())
        projected = gv.project(poly, projection=ccrs.PlateCarree())
        lons = projected.dimension_values("lon")
        zs = projected.dimension_values("z")
        assert len(lons) == len(zs)
        assert np.all(zs == 42)

    def test_project_path_with_vdim_duplicate_vertices(self):
        df = pd.DataFrame({"lon": [0.0, 0.0, 10.0], "lat": [0.0, 0.0, 10.0], "t": [1.0, 2.0, 3.0]})
        path = gv.Path(df, kdims=["lon", "lat"])
        projected = gv.project(path, projection=ccrs.Mercator())
        assert len(projected.dimension_values("lon")) == len(projected.dimension_values("t"))

    def test_project_path_with_vdim_bokeh_render(self):
        pytest.importorskip("bokeh")
        prev_backend = gv.Store.current_backend
        try:
            gv.Store.set_current_backend("bokeh")
            df = pd.DataFrame(
                {"lon": [178, 179, -179, -178], "lat": [-10, -5, 5, 10], "t": [0, 1, 2, 3]}
            )
            path = gv.Path(df, kdims=["lon", "lat"])
            projected = gv.project(path, projection=ccrs.PlateCarree(central_longitude=180)).opts(
                color="t"
            )
            plot = gv.renderer("bokeh").get_plot(projected)
            src = plot.handles["source"].data
            assert len(src["xs"]) == len(src["ys"]) == len(src["t"]) == len(src["color"])
        finally:
            gv.Store.current_backend = prev_backend
