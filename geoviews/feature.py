"""Predefined geographic features for use in GeoViews plots.

Each object in this module is a :class:`~geoviews.element.geo.Feature`,
a thin GeoViews wrapper around a `cartopy.feature.Feature
<https://scitools.org.uk/cartopy/docs/latest/reference/feature.html>`_.
Features provide common physical and cultural map layers, such as
coastlines, land, ocean and borders, without requiring the user to
supply their own geometries.

Since a ``Feature`` is a HoloViews ``Element``, it can be composed with
other elements using the standard ``*`` (overlay) operator, and styled
using ``.opts()``::

    import geoviews as gv
    import geoviews.feature as gf
    gv.extension("bokeh")

    (gf.ocean * gf.land * gf.coastline * gf.borders).opts(
        global_extent=True
    )

Each feature can also be called directly to apply options on a fresh
copy, e.g. ``gf.land(fill_color="green")``, which is equivalent to
``gf.land.opts(fill_color="green")`` applied to a clone of ``gf.land``.

Resolution
----------
Every feature below (with the exception of ``grid``, see below) wraps a
``cartopy.feature.NaturalEarthFeature`` and supports three resolutions,
set via the ``scale`` plot option:

* ``"10m"`` -- 1:10,000,000, the most detailed.
* ``"50m"`` -- 1:50,000,000, an intermediate resolution.
* ``"110m"`` -- 1:110,000,000, the coarsest and fastest to render
  (the default).

The scale can be set with ``.opts(scale="50m")``, for example::

    gf.coastline.opts(scale="50m")

Lower-level access to the underlying geometries at a given scale,
independent of plotting, is available through the
:meth:`~geoviews.element.geo.Feature.geoms` method, e.g.
``gf.coastline.geoms(scale="10m")``.

Downloading the underlying Natural Earth shapefiles requires an
internet connection the first time a given feature/scale combination is
drawn, unless the offline ``cartopy_offlinedata`` package has been
installed; see the `Using Features Offline
<../user_guide/Using_Features_Offline.html>`_ user guide for details.

Available features
-------------------
"""

from cartopy import feature as cf

from .element import Feature

#: Country borders (``cartopy.feature.BORDERS``), as polylines.
borders = Feature(cf.BORDERS, group="Borders")

#: Coastlines (``cartopy.feature.COASTLINE``), as polylines.
coastline = Feature(cf.COASTLINE, group="Coastline")

#: Land polygons (``cartopy.feature.LAND``), typically used as a base
#: layer beneath other features.
land = Feature(cf.LAND, group="Land")

#: Lake polygons (``cartopy.feature.LAKES``).
lakes = Feature(cf.LAKES, group="Lakes")

#: Ocean polygons (``cartopy.feature.OCEAN``).
ocean = Feature(cf.OCEAN, group="Ocean")

#: River centerlines (``cartopy.feature.RIVERS``), as polylines.
rivers = Feature(cf.RIVERS, group="Rivers")

#: Administrative boundaries of states and provinces
#: (``cartopy.feature.STATES``), as polylines.
states = Feature(cf.STATES, group="States")

#: A 30-degree graticule (longitude/latitude grid lines), built from a
#: ``cartopy.feature.NaturalEarthFeature`` fixed at ``"110m"`` scale.
#: Unlike the other features in this module, ``grid`` does not support
#: changing the ``scale`` plot option.
grid = Feature(
    cf.NaturalEarthFeature(category="physical", name="graticules_30", scale="110m"), group="Grid"
)
