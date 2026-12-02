/**
 * Bridge to amCharts 4 (core.js, maps.js, geodata/worldLow.js, themes/animated.js).
 * - Exposes `am4geodata_worldLow` GeoJSON to the WebGL2 3D Globe renderer.
 * - Mounts an interactive amCharts 4 Orthographic 3D vector globe when toggled ON,
 *   hiding the WebGL2 canvas while active to prevent D3D11/Skia compositor flickering.
 */
export class AmChartsBridge {
    chart = null;
    containerId;
    onRequest2D;
    constructor(containerId, onRequest2D) {
        this.containerId = containerId;
        this.onRequest2D = onRequest2D;
    }
    hasGeodata() {
        return typeof am4geodata_worldLow !== "undefined" && Boolean(am4geodata_worldLow?.features);
    }
    getGeodata() {
        return typeof am4geodata_worldLow !== "undefined" ? am4geodata_worldLow : undefined;
    }
    setOverlayVisible(visible, lat, lon) {
        const el = document.getElementById(this.containerId);
        const canvas = document.getElementById("globe-canvas");
        if (!el)
            return;
        if (!visible) {
            el.classList.add("hidden");
            if (canvas)
                canvas.classList.remove("hidden");
            this.dispose();
            return;
        }
        if (canvas)
            canvas.classList.add("hidden");
        el.classList.remove("hidden");
        if (!this.chart && typeof am4core !== "undefined" && typeof am4maps !== "undefined") {
            this.initOrthographicChart(lat, lon);
        }
        else if (this.chart) {
            this.syncView(lat, lon);
        }
    }
    syncView(lat, lon) {
        if (!this.chart)
            return;
        this.chart.deltaLongitude = -lon;
        this.chart.deltaLatitude = -lat;
    }
    initOrthographicChart(lat, lon) {
        // Disable animated theme & heavy SVG filters to prevent QtWebEngine D3D11 compositor crashes
        am4core.options.autoSetClassName = false;
        const chart = am4core.create(this.containerId, am4maps.MapChart);
        if (this.hasGeodata()) {
            chart.geodata = am4geodata_worldLow;
        }
        chart.projection = new am4maps.projections.Orthographic();
        chart.panBehavior = "rotateLongLat";
        chart.maxZoomLevel = 4;
        chart.zoomDuration = 0;
        chart.interpolationDuration = 0;
        chart.deltaLongitude = -lon;
        chart.deltaLatitude = -lat;
        chart.backgroundSeries.mapPolygons.template.polygon.fill = am4core.color("#06101f");
        chart.backgroundSeries.mapPolygons.template.polygon.fillOpacity = 1.0;
        // Hook wheel zoom to transition to 2D street tiles when zooming past maxZoomLevel
        chart.events.on("zoomlevelchanged", () => {
            if (chart.zoomLevel >= 3.9 && this.onRequest2D) {
                this.onRequest2D(-chart.deltaLatitude, -chart.deltaLongitude);
            }
        });
        const polygonSeries = chart.series.push(new am4maps.MapPolygonSeries());
        polygonSeries.useGeodata = true;
        const template = polygonSeries.mapPolygons.template;
        template.tooltipText = "{name} ({id})";
        template.fill = am4core.color("#0d2840");
        template.fillOpacity = 0.85;
        template.stroke = am4core.color("#38bdf8");
        template.strokeWidth = 0.7;
        const hoverState = template.states.create("hover");
        hoverState.properties.fill = am4core.color("#0ea5e9");
        hoverState.properties.fillOpacity = 0.95;
        const graticuleSeries = chart.series.push(new am4maps.GraticuleSeries());
        graticuleSeries.mapLines.template.line.stroke = am4core.color("#38bdf8");
        graticuleSeries.mapLines.template.line.strokeOpacity = 0.14;
        this.chart = chart;
    }
    dispose() {
        if (this.chart) {
            this.chart.dispose();
            this.chart = null;
        }
    }
}
//# sourceMappingURL=amcharts_bridge.js.map