import holoviews as hv
import pytest
from bokeh.document import Document
from bokeh.models import BBoxTileSource, QUADKEYTileSource, WMTSTileSource

import geoviews as gv
from geoviews.plotting.bokeh import TilePlot
from geoviews.tile_sources import _ATTRIBUTIONS, OSM, EsriImagery, EsriNatGeo

from .test_bokeh_plot import TestBokehPlot, bokeh_renderer


class TestWMTSPlot(TestBokehPlot):
    def test_xyzservices_tileprovider(self):
        xyzservices = pytest.importorskip("xyzservices")
        osm = xyzservices.providers.OpenStreetMap.Mapnik

        tiles = gv.WMTS(osm)
        plot = bokeh_renderer.get_plot(tiles)
        glyph = plot.handles["glyph"]
        assert glyph.attribution == osm.html_attribution
        assert glyph.url == osm.build_url(scale_factor="@2x")
        assert glyph.max_zoom == osm.max_zoom

    def test_max_zoom_default(self):
        tile_source = TilePlot(OSM).get_data(OSM, (0, 0, 0, 0), {})[1]["tile_source"]
        assert tile_source.max_zoom == 19

    def test_dynamicmap_updates_attribution_and_zoom(self):
        stream = hv.streams.Stream.define("basemap", bm=OSM)()
        dmap = hv.DynamicMap(lambda bm: bm, streams=[stream])
        plot = bokeh_renderer.get_plot(dmap)

        for bm, expected_attr, expected_max_zoom in [
            (EsriImagery, _ATTRIBUTIONS[("arcgis", "Imagery")], 19),
            (EsriNatGeo, _ATTRIBUTIONS[("arcgis", "NatGeo")], 16),
            (gv.WMTS("https://example.invalid/{Z}/{X}/{Y}.png"), "", 30),
        ]:
            stream.event(bm=bm)
            plot.update(plot.keys[-1])
            renderer = plot.handles["glyph_renderer"]
            glyph = plot.handles["glyph"]
            assert renderer.tile_source is glyph
            assert isinstance(glyph, WMTSTileSource)
            assert glyph.url == bm.data
            assert glyph.attribution == expected_attr
            assert glyph.max_zoom == expected_max_zoom

    def test_dynamicmap_replaces_tile_source_type(self):
        bbox_url = (
            "https://server.arcgisonline.com/arcgis/rest/services/World_Imagery/"
            "MapServer/export?bbox={XMIN},{YMIN},{XMAX},{YMAX}&size=512,512"
        )
        quad_url = "https://example.invalid/tiles/{Q}.png"
        bbox_tile = gv.WMTS(bbox_url)
        quad_tile = gv.WMTS(quad_url)

        stream = hv.streams.Stream.define("basemap", bm=OSM)()
        dmap = hv.DynamicMap(lambda bm: bm.opts(alpha=0.5), streams=[stream])
        plot = bokeh_renderer.get_plot(dmap)
        doc = Document()
        doc.add_root(plot.state)

        def _collect_tile_source_models(obj, names):
            if isinstance(obj, dict):
                if obj.get("name") in ("WMTSTileSource", "BBoxTileSource", "QUADKEYTileSource"):
                    names.append(obj["name"])
                for value in obj.values():
                    _collect_tile_source_models(value, names)
            elif isinstance(obj, list):
                for value in obj:
                    _collect_tile_source_models(value, names)

        transitions = [
            (bbox_tile, BBoxTileSource, bbox_url, _ATTRIBUTIONS[("arcgis", "Imagery")]),
            (quad_tile, QUADKEYTileSource, quad_url, ""),
            (OSM, WMTSTileSource, OSM.data, _ATTRIBUTIONS[("openstreetmap",)]),
        ]
        for bm, expected_cls, expected_url, expected_attr in transitions:
            stream.event(bm=bm)
            plot.update(plot.keys[-1])
            renderer = plot.handles["glyph_renderer"]
            glyph = plot.handles["glyph"]
            assert renderer in plot.state.renderers
            assert renderer.tile_source is glyph
            assert renderer.alpha == 0.5
            assert renderer.level == "underlay"
            assert isinstance(glyph, expected_cls)
            assert glyph.url == expected_url
            assert glyph.attribution == expected_attr
            model_names = []
            _collect_tile_source_models(doc.to_json().content, model_names)
            assert model_names == [expected_cls.__name__]

    def test_dynamicmap_bbox_initial_to_wmts_and_quadkey(self):
        bbox_url = "https://example.invalid/export?bbox={XMIN},{YMIN},{XMAX},{YMAX}"
        quad_url = "https://example.invalid/tiles/{Q}.png"
        stream = hv.streams.Stream.define("basemap", bm=gv.WMTS(bbox_url))()
        dmap = hv.DynamicMap(lambda bm: bm, streams=[stream])
        plot = bokeh_renderer.get_plot(dmap)

        assert isinstance(plot.handles["glyph_renderer"].tile_source, BBoxTileSource)

        stream.event(bm=OSM)
        plot.update(plot.keys[-1])
        assert isinstance(plot.handles["glyph_renderer"].tile_source, WMTSTileSource)
        assert plot.handles["glyph_renderer"].tile_source is plot.handles["glyph"]
        assert plot.handles["glyph"].attribution == _ATTRIBUTIONS[("openstreetmap",)]

        stream.event(bm=gv.WMTS(quad_url))
        plot.update(plot.keys[-1])
        assert isinstance(plot.handles["glyph_renderer"].tile_source, QUADKEYTileSource)
        assert plot.handles["glyph_renderer"].tile_source is plot.handles["glyph"]
        assert plot.handles["glyph"].attribution == ""

    def test_dynamicmap_preserves_style_max_zoom_override(self):
        stream = hv.streams.Stream.define("basemap", bm=OSM)()
        dmap = hv.DynamicMap(lambda bm: bm.opts(max_zoom=12), streams=[stream])
        plot = bokeh_renderer.get_plot(dmap)
        assert plot.handles["glyph"].max_zoom == 12

        stream.event(bm=EsriNatGeo)
        plot.update(plot.keys[-1])
        assert plot.handles["glyph"].max_zoom == 12
        assert plot.handles["glyph"].attribution == _ATTRIBUTIONS[("arcgis", "NatGeo")]

        stream.event(bm=gv.WMTS("https://example.invalid/export?bbox={XMIN},{YMIN},{XMAX},{YMAX}"))
        plot.update(plot.keys[-1])
        assert isinstance(plot.handles["glyph"], BBoxTileSource)
        assert plot.handles["glyph"].max_zoom == 12

    def test_dynamicmap_resets_xyzservices_zoom_and_attribution(self):
        xyzservices = pytest.importorskip("xyzservices")
        provider = xyzservices.TileProvider(
            name="Custom",
            url="https://example.invalid/{z}/{x}/{y}.png",
            attribution="Custom attribution",
            min_zoom=2,
            max_zoom=18,
        )
        plain_url = "https://other.invalid/{Z}/{X}/{Y}.png"
        stream = hv.streams.Stream.define("basemap", bm=gv.WMTS(provider))()
        dmap = hv.DynamicMap(lambda bm: bm, streams=[stream])
        plot = bokeh_renderer.get_plot(dmap)

        glyph = plot.handles["glyph"]
        assert (glyph.min_zoom, glyph.max_zoom, glyph.attribution) == (2, 18, "Custom attribution")

        stream.event(bm=gv.WMTS(plain_url))
        plot.update(plot.keys[-1])
        glyph = plot.handles["glyph"]
        assert (glyph.url, glyph.min_zoom, glyph.max_zoom, glyph.attribution) == (
            plain_url,
            0,
            30,
            "",
        )

    def test_dynamicmap_overlay_replaces_tile_source_type(self):
        bbox_url = "https://example.invalid/export?bbox={XMIN},{YMIN},{XMAX},{YMAX}"
        stream = hv.streams.Stream.define("basemap", bm=OSM)()
        overlay = hv.DynamicMap(lambda bm: bm * gv.Points([(0, 0)]), streams=[stream])
        plot = bokeh_renderer.get_plot(overlay)
        tile_plot = plot.subplots[("WMTS", "I")]

        assert isinstance(tile_plot.handles["glyph"], WMTSTileSource)
        stream.event(bm=gv.WMTS(bbox_url))
        plot.update(plot.keys[-1])
        assert isinstance(tile_plot.handles["glyph"], BBoxTileSource)
        assert tile_plot.handles["glyph_renderer"].tile_source is tile_plot.handles["glyph"]
