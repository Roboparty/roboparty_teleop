import type React from "react";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

/** Render inside a router; the wrapper survives `rerender`, so components keep `useNavigate`. */
export function renderInRouter(ui: React.ReactElement, path = "/capture") {
  return render(ui, {
    wrapper: ({ children }) => <MemoryRouter initialEntries={[path]}>{children}</MemoryRouter>,
  });
}
