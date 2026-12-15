import { expect, test, vi, describe, beforeEach } from "vitest";

const { mockCreate, mockGet, mockPost, mockDelete, mockInterceptors } =
  vi.hoisted(() => {
    const mockGet = vi.fn();
    const mockPost = vi.fn();
    const mockDelete = vi.fn();
    const mockInterceptors = {
      response: {
        use: vi.fn(),
      },
    };
    // eslint-disable-next-line
    const mockCreate = vi.fn((config?: any) => ({
      get: mockGet,
      post: mockPost,
      delete: mockDelete,
      interceptors: mockInterceptors,
    }));
    return { mockCreate, mockGet, mockPost, mockDelete, mockInterceptors };
  });

// Mock axios module
vi.mock("axios", () => {
  return {
    default: {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      create: (config?: any) => (mockCreate as any)(config),
    },
  };
});

// Import after setting up mocks
import {
  apiClient,
  getBasins,
  getForm,
  getForms,
  getSubmissions,
} from "../api";

describe("API Client", () => {
  beforeEach(() => {
    // Only clear the mockGet call history, do not clear mockCreate
    // because mockCreate was called once during module import.
    mockGet.mockClear();
  });

  test("apiClient is configured with correct baseURL and headers", () => {
    expect(mockCreate).toHaveBeenCalledWith({
      baseURL: "/api/v1",
      headers: {
        "Content-Type": "application/json",
      },
      withCredentials: true,
    });
    expect(apiClient).toBeDefined();
  });

  test("apiClient has 401 interceptor configured", () => {
    expect(mockInterceptors.response.use).toHaveBeenCalled();
  });

  test("getBasins fetches data from correct endpoint and returns response data", async () => {
    const mockData = [{ id: "basin-1", name: "Mara Basin" }];
    mockGet.mockResolvedValue({ data: mockData });

    const result = await getBasins();

    expect(apiClient.get).toHaveBeenCalledWith("/basins");
    expect(result).toEqual(mockData);
  });

  test("getSubmissions forwards basin_id and reported_country params", async () => {
    mockGet.mockResolvedValue({ data: [] });
    await getSubmissions({
      status: "APPROVED",
      basin_id: "kagera-uuid",
      reported_country: "Burundi",
    });
    expect(mockGet).toHaveBeenCalledWith("/submissions", {
      params: {
        status: "APPROVED",
        basin_id: "kagera-uuid",
        reported_country: "Burundi",
      },
    });
  });

  test("getForms and getForm forward lang params", async () => {
    mockGet.mockResolvedValue({ data: [{ id: 1, name: "Kagera" }] });
    const forms = await getForms({ lang: "fr" });
    expect(mockGet).toHaveBeenCalledWith("/forms", { params: { lang: "fr" } });
    expect(forms).toEqual([{ id: 1, name: "Kagera" }]);

    mockGet.mockResolvedValue({ data: { id: 1, name: "Kagera" } });
    const form = await getForm(1, { lang: "rw" });
    expect(mockGet).toHaveBeenCalledWith("/forms/1", {
      params: { lang: "rw" },
    });
    expect(form).toEqual({ id: 1, name: "Kagera" });
  });
});
