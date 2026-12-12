import pyviz_comms as comms
from holoviews.plotting.bokeh.element import ElementPlot
from param import concrete_descendents
from shapely.geometry import LinearRing

import geoviews as gv

bokeh_renderer = gv.Store.renderers["bokeh"]


class TestBokehPlot:
    def setup_method(self):
        self.previous_backend = gv.Store.current_backend
        self.comm_manager = bokeh_renderer.comm_manager
        bokeh_renderer.comm_manager = comms.CommManager
        gv.Store.set_current_backend("bokeh")
        self._padding = {}
        for plot in concrete_descendents(ElementPlot).values():
            self._padding[plot] = plot.padding
            plot.padding = 0

    def teardown_method(self):
        gv.Store.current_backend = self.previous_backend
        bokeh_renderer.comm_manager = self.comm_manager
        for plot, padding in self._padding.items():
            plot.padding = padding

    def test_shape_linearring_bokeh(self):
        ring = LinearRing([(0, 0), (0, 1), (1, 1), (0, 0)])
        plot = bokeh_renderer.get_plot(gv.Shape(ring))
        assert len(plot.handles["source"].data["xs"]) == 1
        assert len(plot.handles["source"].data["ys"]) == 1
