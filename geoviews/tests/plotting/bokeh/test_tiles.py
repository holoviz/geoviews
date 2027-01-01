import pytest
from bokeh.models import WMTSTileSource

import geoviews as gv
from geoviews.plotting.bokeh import TilePlot
from geoviews.tile_sources import _ATTRIBUTIONS, OSM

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

    def test_custom_tile_source_attribution(self):
        url = "https://example.invalid/{Z}/{X}/{Y}.png"
        attribution = '<a href="https://example.invalid/">Example maps</a>'
        tiles = gv.WMTS(WMTSTileSource(url=url, attribution=attribution))
        for element in (tiles, tiles.clone(), tiles.relabel("Local tiles")):
            assert element.data == url
            glyph = bokeh_renderer.get_plot(element).handles["glyph"]
            assert glyph.url == url
            assert glyph.attribution == attribution

        replacement = tiles.clone("https://other.invalid/{Z}/{X}/{Y}.png")
        assert bokeh_renderer.get_plot(replacement).handles["glyph"].attribution == ""
        replacement = tiles.clone(WMTSTileSource(url=url, attribution="New credit"))
        assert bokeh_renderer.get_plot(replacement).handles["glyph"].attribution == "New credit"

    @pytest.mark.parametrize("attribution", ["", "Custom map credit"])
    def test_recognized_tile_source_attribution(self, attribution):
        tiles = gv.WMTS(WMTSTileSource(url=OSM.data, attribution=attribution))
        glyph = bokeh_renderer.get_plot(tiles).handles["glyph"]
        assert glyph.attribution == (attribution or _ATTRIBUTIONS[("openstreetmap",)])

    def test_update_tile_source_attribution(self):
        url = "https://example.invalid/{Z}/{X}/{Y}.png"
        frames = gv.HoloMap(
            {
                0: gv.WMTS(url),
                1: gv.WMTS(WMTSTileSource(url=url, attribution="Custom map credit")),
                2: gv.WMTS("https://other.invalid/{Z}/{X}/{Y}.png"),
            }
        )
        plot = bokeh_renderer.get_plot(frames)
        for key, credit in [(0, ""), (1, "Custom map credit"), (2, "")]:
            plot.update(key)
            assert plot.handles["glyph"].attribution == credit

    def test_max_zoom_default(self):
        tile_source = TilePlot(OSM).get_data(OSM, (0, 0, 0, 0), {})[1]["tile_source"]
        assert tile_source.max_zoom == 19
