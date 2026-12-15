import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import DataOverviewPage from "../page";

const { mockGet } = vi.hoisted(() => ({
  mockGet: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  adminApiClient: {
    get: mockGet,
  },
}));

vi.mock("../../layout", () => ({
  useAdminForms: () => ({
    forms: [
      { id: "form-1", name: "Kagera Wetland Monitoring" },
      { id: "form-2", name: "Pollution Reporting Form" },
    ],
  }),
}));

vi.mock("@/context/static-data-context", () => ({
  useStaticData: () => ({
    basins: [
      { id: "b-mara", code: "MARA", name: "Mara Basin" },
      { id: "b-sio", code: "SIO_SITEKO", name: "Sio-Siteko Basin" },
      { id: "b-kagera", code: "KAGERA", name: "Kagera River" },
    ],
  }),
}));

vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: (props: Record<string, unknown>) => <img alt="" {...props} />,
}));

describe("Admin DataOverviewPage", () => {
  beforeEach(() => {
    mockGet.mockReset();
    mockGet.mockResolvedValue({ data: [] });
  });

  test("renders dynamic basins including Kagera River and filters by basin_id", async () => {
    render(<DataOverviewPage />);

    await waitFor(() => {
      expect(mockGet).toHaveBeenCalledWith("/submissions", {
        params: { status: "PENDING" },
      });
    });

    const kageraOption = screen.getByRole("option", {
      name: "Kagera River",
    }) as HTMLOptionElement;
    expect(kageraOption.value).toBe("b-kagera");

    const basinSelect = kageraOption.closest("select") as HTMLSelectElement;
    fireEvent.change(basinSelect, { target: { value: "b-kagera" } });

    await waitFor(() => {
      expect(mockGet).toHaveBeenLastCalledWith("/submissions", {
        params: { status: "PENDING", basin_id: "b-kagera" },
      });
    });
  });
});
