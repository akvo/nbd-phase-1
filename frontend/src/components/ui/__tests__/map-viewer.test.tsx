import { render } from "@testing-library/react";
import MapViewer from "../map-viewer";
import { expect, test, vi } from "vitest";

vi.mock("react-leaflet", () => {
  return {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    MapContainer: ({ children }: any) => (
      <div data-testid="map-container">{children}</div>
    ),
    TileLayer: () => <div data-testid="tile-layer" />,
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    Marker: ({ children, icon }: any) => (
      <div data-testid="marker" data-icon-html={icon?.html || ""}>
        {children}
      </div>
    ),
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    Popup: ({ children }: any) => <div data-testid="popup">{children}</div>,
    ZoomControl: () => <div data-testid="zoom-control" />,
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    GeoJSON: ({ data }: any) => (
      <div data-testid="geojson" data-geojson={JSON.stringify(data)} />
    ),
    useMap: () => ({
      fitBounds: vi.fn(),
      setView: vi.fn(),
    }),
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    LayersControl: Object.assign(
      ({ children }: any) => <div data-testid="layers-control">{children}</div>,
      {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        BaseLayer: ({ children }: any) => (
          <div data-testid="base-layer">{children}</div>
        ),
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        Overlay: ({ children }: any) => (
          <div data-testid="overlay">{children}</div>
        ),
      }
    ),
  };
});

vi.mock("leaflet", () => {
  return {
    divIcon: vi.fn((opts) => opts),
    geoJSON: () => ({
      getBounds: vi.fn(() => "mockBounds"),
    }),
  };
});

test("renders map container and mounts leaflet components", () => {
  const center: [number, number] = [0, 0];
  const { container } = render(<MapViewer center={center} zoom={13} />);
  expect(container.firstChild).toBeInTheDocument();
});

test("renders basin geometry overlay when provided", () => {
  const center: [number, number] = [0, 0];
  const mockGeoJson = {
    type: "Feature",
    geometry: { type: "MultiPolygon", coordinates: [] },
  };
  const { getByTestId } = render(
    <MapViewer center={center} zoom={13} basinGeometry={mockGeoJson} />
  );
  expect(getByTestId("geojson")).toBeInTheDocument();
});

test("renders gray default icon for UNSCORED site markers instead of critical red", () => {
  const center: [number, number] = [0, 0];
  const { getAllByTestId } = render(
    <MapViewer
      center={center}
      zoom={13}
      markers={[
        {
          position: [0, 0],
          popupText: "Site 1 (No Data)",
          type: "site",
          status: "UNSCORED",
          code: "KAG-001",
        },
        {
          position: [0.1, 0.1],
          popupText: "Site 2 (E)",
          type: "site",
          status: "E",
          code: "KAG-002",
        },
      ]}
    />
  );
  const markers = getAllByTestId("marker");
  expect(markers[0].getAttribute("data-icon-html")).toContain("bg-slate-500");
  expect(markers[0].getAttribute("data-icon-html")).not.toContain("bg-red-600");
  expect(markers[1].getAttribute("data-icon-html")).toContain("bg-red-600");
});
