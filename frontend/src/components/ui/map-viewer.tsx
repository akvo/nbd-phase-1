import React, { useEffect, useState, useMemo } from "react";
import {
  MapContainer,
  TileLayer,
  Marker,
  ZoomControl,
  GeoJSON,
  useMap,
  LayersControl,
} from "react-leaflet";
import * as L from "leaflet";
import { Loader } from "@/components/ui/loader";

interface MapMarker {
  position: [number, number];
  popupText?: string;
  type: "site" | "incident";
  status?: string;
  code?: string;
  name?: string;
  score?: number | null;
  description?: string;
  additionalInfo?: string;
}

interface MapViewerProps {
  center: [number, number];
  zoom: number;
  markers?: MapMarker[];
  className?: string;
  zoomOffsetClass?: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  basinGeometry?: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  wetlandGeometry?: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  wardGeometry?: any;
  onSelectMarker?: (code: string, type: "site" | "incident") => void;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  choroplethLayers?: any[];
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  selectedSubCounty?: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  onSelectSubCounty?: (feature: any) => void;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  selectedWard?: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  onSelectWard?: (feature: any) => void;
}

function MapController({
  center,
  zoom,
  basinGeometry,
  wetlandGeometry,
  wardGeometry,
  choroplethLayers,
}: {
  center?: [number, number];
  zoom?: number;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  basinGeometry: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  wetlandGeometry: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  wardGeometry?: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  choroplethLayers: any;
}) {
  const map = useMap();
  const centerLat = center?.[0];
  const centerLng = center?.[1];

  // 1. Immediately reposition map whenever center or zoom changes (e.g. basin switch)
  useEffect(() => {
    if (
      centerLat !== undefined &&
      centerLng !== undefined &&
      zoom &&
      typeof map.setView === "function"
    ) {
      map.setView([centerLat, centerLng], zoom, { animate: true });
    }
  }, [centerLat, centerLng, zoom, map]);

  // 2. Smoothly fit precise bounding box when vector geometries load
  useEffect(() => {
    const targetGeom =
      wardGeometry ||
      wetlandGeometry ||
      (choroplethLayers && choroplethLayers.length > 0
        ? { type: "FeatureCollection", features: choroplethLayers }
        : null) ||
      basinGeometry;
    if (
      targetGeom &&
      (targetGeom.features?.length || targetGeom.coordinates?.length)
    ) {
      try {
        const layer = L.geoJSON(targetGeom);
        const bounds = layer.getBounds();
        if (
          bounds &&
          bounds.isValid &&
          bounds.isValid() &&
          typeof map.fitBounds === "function"
        ) {
          map.fitBounds(bounds, { padding: [30, 30], maxZoom: 13 });
        }
      } catch (err) {
        console.error("Failed to fit bounds to geometry:", err);
      }
    }
  }, [basinGeometry, wetlandGeometry, wardGeometry, choroplethLayers, map]);

  return null;
}

const getChoroplethColor = (count: number) => {
  if (count >= 16) return "#dc2626"; // red-600
  if (count >= 6) return "#f97316"; // orange-500
  if (count >= 1) return "#fbbf24"; // amber-400 (visible warm amber/yellow)
  return "#f1f5f9"; // slate-100
};

export default function MapViewer({
  center,
  zoom,
  markers = [],
  className,
  zoomOffsetClass,
  basinGeometry,
  wetlandGeometry,
  wardGeometry,
  onSelectMarker,
  choroplethLayers = [],
  selectedSubCounty,
  onSelectSubCounty,
  selectedWard,
  onSelectWard,
}: MapViewerProps) {
  const [isMounted, setIsMounted] = useState(false);

  useEffect(() => {
    setIsMounted(true);
  }, []);

  const icons = useMemo(() => {
    if (!isMounted || typeof window === "undefined" || !L) return null;

    const createIcon = (
      type: "site" | "incident" | "siteDefault",
      status?: string
    ) => {
      let pingBg: string;
      let centerBg: string;

      if (type === "siteDefault" || status === "UNSCORED" || !status) {
        return L.divIcon({
          html: `<div class="relative flex items-center justify-center w-6 h-6">
              <span class="absolute inline-flex h-full w-full rounded-full bg-slate-300 opacity-60"></span>
              <div class="relative rounded-full h-4.5 w-4.5 bg-slate-500 border border-white shadow"></div>
            </div>`,
          className: "custom-leaflet-icon",
          iconSize: [24, 24],
          iconAnchor: [12, 12],
        });
      }

      if (type === "site") {
        if (status === "A" || status === "B") {
          pingBg = "bg-green-400";
          centerBg = "bg-green-600";
        } else if (status === "C") {
          pingBg = "bg-amber-400";
          centerBg = "bg-amber-500";
        } else if (status === "D" || status === "E") {
          pingBg = "bg-red-400";
          centerBg = "bg-red-600";
        } else {
          return L.divIcon({
            html: `<div class="relative flex items-center justify-center w-6 h-6">
                <span class="absolute inline-flex h-full w-full rounded-full bg-slate-300 opacity-60"></span>
                <div class="relative rounded-full h-4.5 w-4.5 bg-slate-500 border border-white shadow"></div>
              </div>`,
            className: "custom-leaflet-icon",
            iconSize: [24, 24],
            iconAnchor: [12, 12],
          });
        }

        return L.divIcon({
          html: `<div class="relative flex items-center justify-center w-6 h-6">
              <span class="absolute inline-flex h-full w-full rounded-full ${pingBg} opacity-60 animate-ping"></span>
              <div class="relative rounded-full h-4.5 w-4.5 ${centerBg} border border-white shadow"></div>
            </div>`,
          className: "custom-leaflet-icon",
          iconSize: [24, 24],
          iconAnchor: [12, 12],
        });
      }

      // Incident warning pin
      if (status === "Critical") {
        pingBg = "bg-red-400";
        centerBg = "bg-red-600";
      } else if (status === "Elevated") {
        pingBg = "bg-amber-400";
        centerBg = "bg-amber-500";
      } else {
        pingBg = "bg-yellow-400";
        centerBg = "bg-yellow-500";
      }

      return L.divIcon({
        html: `<div class="relative flex items-center justify-center w-8 h-8">
            <span class="absolute inline-flex h-full w-full rounded-full ${pingBg} opacity-75 animate-ping"></span>
            <div class="relative flex items-center justify-center rounded-full h-6 w-6 ${centerBg} border border-white shadow text-white font-bold text-xs">!</div>
          </div>`,
        className: "custom-leaflet-icon",
        iconSize: [32, 32],
        iconAnchor: [16, 16],
      });
    };

    return {
      siteDefault: createIcon("siteDefault"),
      siteA: createIcon("site", "A"),
      siteB: createIcon("site", "B"),
      siteC: createIcon("site", "C"),
      siteD: createIcon("site", "D"),
      siteE: createIcon("site", "E"),
      incidentCritical: createIcon("incident", "Critical"),
      incidentElevated: createIcon("incident", "Elevated"),
      incidentModerate: createIcon("incident", "Moderate"),
    };
  }, [isMounted]);

  if (!isMounted || !icons) {
    return <Loader message="Loading Regional Map (Component)..." />;
  }

  const countHash = choroplethLayers
    ? choroplethLayers
        .map((f: any) => f.properties?.incidentCount || 0)
        .join(",")
    : "";

  return (
    <div
      className={`${className || ""} ${zoomOffsetClass || ""}`}
      style={{ width: "100%", height: "100%" }}
    >
      <MapContainer
        center={center}
        zoom={zoom}
        scrollWheelZoom={true}
        zoomControl={false}
        style={{ width: "100%", height: "100%" }}
        key={`nbd-map-${center[0]}-${center[1]}`}
      >
        <LayersControl position="topright">
          <LayersControl.BaseLayer checked name="Google Hybrid">
            <TileLayer
              attribution="&copy; Google Maps"
              url="https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}"
            />
          </LayersControl.BaseLayer>
          <LayersControl.BaseLayer name="Google Terrain">
            <TileLayer
              attribution="&copy; Google Maps"
              url="https://mt1.google.com/vt/lyrs=p&x={x}&y={y}&z={z}"
            />
          </LayersControl.BaseLayer>
          <LayersControl.BaseLayer name="OpenStreetMap">
            <TileLayer
              attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
              url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
            />
          </LayersControl.BaseLayer>
        </LayersControl>
        <ZoomControl position="bottomright" />
        <MapController
          center={center}
          zoom={zoom}
          basinGeometry={basinGeometry}
          wetlandGeometry={wetlandGeometry}
          wardGeometry={wardGeometry}
          choroplethLayers={choroplethLayers}
        />

        {choroplethLayers && choroplethLayers.length > 0 && (
          <GeoJSON
            key={`choropleth-${countHash}-${selectedSubCounty?.properties?.name || ""}`}
            data={
              { type: "FeatureCollection", features: choroplethLayers } as any
            }
            onEachFeature={(feature, layer) => {
              const count = feature.properties?.incidentCount || 0;
              const isSelected =
                selectedSubCounty &&
                selectedSubCounty.properties?.name === feature.properties?.name;

              if (typeof (layer as any).setStyle === "function") {
                (layer as any).setStyle({
                  fillColor: getChoroplethColor(count),
                  fillOpacity: isSelected ? 0.8 : 0.45,
                  color: isSelected ? "#2563eb" : "#475569",
                  weight: isSelected ? 3.5 : 1.5,
                  opacity: 0.8,
                });
              }

              // eslint-disable-next-line @typescript-eslint/no-explicit-any
              if (typeof (layer as any).bindTooltip === "function") {
                const wardName =
                  feature.properties?.name ||
                  feature.properties?.Ward ||
                  "Ward Boundary";
                const subName =
                  feature.properties?.subCountyName ||
                  feature.properties?.["Sub-County"] ||
                  "";
                const label = subName
                  ? `<b>${wardName}</b> (${subName})`
                  : `<b>${wardName}</b>`;

                // eslint-disable-next-line @typescript-eslint/no-explicit-any
                (layer as any).bindTooltip(
                  `<div>${label}<br/><span style="font-size: 11px; opacity: 0.8;">${count} incident${count === 1 ? "" : "s"}</span></div>`,
                  { sticky: true }
                );
              }

              layer.on({
                mouseover: (e) => {
                  const l = e.target;
                  if (!isSelected && typeof l.setStyle === "function") {
                    l.setStyle({
                      fillOpacity: 0.75,
                      color: "#1e293b",
                    });
                  }
                },
                mouseout: (e) => {
                  const l = e.target;
                  if (!isSelected && typeof l.setStyle === "function") {
                    l.setStyle({
                      fillOpacity: 0.45,
                      color: "#475569",
                    });
                  }
                },
                click: () => {
                  if (onSelectSubCounty) {
                    onSelectSubCounty(feature);
                  }
                },
              });
            }}
          />
        )}

        {wardGeometry && selectedWard && (
          <GeoJSON
            key={`ward-layer-${selectedWard?.properties?.Ward || selectedWard?.properties?.name || "all"}`}
            data={wardGeometry}
            onEachFeature={(feature, layer) => {
              const wardName =
                feature.properties?.Ward ||
                feature.properties?.name ||
                "Ward Boundary";
              const isSelected =
                selectedWard &&
                (selectedWard.properties?.Ward === wardName ||
                  selectedWard.properties?.name === wardName);

              // eslint-disable-next-line @typescript-eslint/no-explicit-any
              if (typeof (layer as any).setStyle === "function") {
                // eslint-disable-next-line @typescript-eslint/no-explicit-any
                (layer as any).setStyle({
                  fillColor: "#8b5cf6",
                  fillOpacity: isSelected ? 0.55 : 0.25,
                  color: isSelected ? "#6d28d9" : "#7c3aed",
                  weight: isSelected ? 3 : 1.5,
                  dashArray: "3, 3",
                });
              }

              // eslint-disable-next-line @typescript-eslint/no-explicit-any
              if (typeof (layer as any).bindTooltip === "function") {
                // eslint-disable-next-line @typescript-eslint/no-explicit-any
                (layer as any).bindTooltip(`<b>${wardName}</b>`, {
                  sticky: true,
                });
              }

              layer.on({
                mouseover: (e) => {
                  const l = e.target;
                  if (!isSelected && typeof l.setStyle === "function") {
                    l.setStyle({
                      fillOpacity: 0.45,
                      weight: 2.5,
                    });
                  }
                },
                mouseout: (e) => {
                  const l = e.target;
                  if (!isSelected && typeof l.setStyle === "function") {
                    l.setStyle({
                      fillOpacity: 0.25,
                      weight: 1.5,
                    });
                  }
                },
                click: () => {
                  if (onSelectWard) {
                    onSelectWard(feature);
                  }
                },
              });
            }}
          />
        )}

        {wetlandGeometry && (
          <GeoJSON
            key={JSON.stringify(wetlandGeometry)}
            data={wetlandGeometry}
            interactive={false}
            style={{
              color: "#14b8a6",
              weight: 2,
              opacity: 0.9,
              fillColor: "#14b8a6",
              fillOpacity: 0.12,
            }}
          />
        )}

        {basinGeometry && (
          <GeoJSON
            key={JSON.stringify(basinGeometry)}
            data={basinGeometry}
            interactive={false}
            style={{
              color: "#0d9488",
              weight: 2,
              opacity: 0.8,
              fillColor: "#0d9488",
              fillOpacity: 0.05,
            }}
          />
        )}
        {markers.map((marker, index) => {
          let icon;
          if (marker.type === "site") {
            if (marker.status === "A") icon = icons.siteA;
            else if (marker.status === "B") icon = icons.siteB;
            else if (marker.status === "C") icon = icons.siteC;
            else if (marker.status === "D") icon = icons.siteD;
            else if (marker.status === "E") icon = icons.siteE;
            else icon = icons.siteDefault;
          } else {
            if (marker.status === "Critical") icon = icons.incidentCritical;
            else if (marker.status === "Elevated")
              icon = icons.incidentElevated;
            else icon = icons.incidentModerate;
          }
          if (!icon) return null;
          return (
            <Marker
              key={index}
              position={marker.position}
              icon={icon}
              eventHandlers={{
                click: () => {
                  if (onSelectMarker && marker.code) {
                    onSelectMarker(marker.code, marker.type);
                  }
                },
              }}
            />
          );
        })}
      </MapContainer>
    </div>
  );
}
