import { search } from "./search.js";
import { debounce } from "./debounce.js";

export function bindSearchBox(input, getFilters, render) {
  input.addEventListener(
    "input",
    debounce(async () => {
      render(await search(input.value, getFilters()));
    }, 300),
  );
}
