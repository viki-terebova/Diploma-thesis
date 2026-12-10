// The top bar: where the reader is.
import { Fragment } from "react";
import { Link, useLocation } from "react-router";

const LISTS: Record<string, string> = { changes: "Changes", proposals: "Proposals", jobs: "Jobs", models: "Models", help: "Help" };

function trail(path: string): { label: string; to?: string }[] {
  const [list, id] = path.split("/").filter(Boolean);
  if (!list || !LISTS[list]) return [{ label: "Overview" }];
  if (!id) return [{ label: LISTS[list] }];
  return [{ label: LISTS[list], to: `/${list}` }, { label: id }];
}

export default function AppTopBar() {
  const items = trail(useLocation().pathname);
  return (
    <header className="sticky top-0 z-20 hidden h-12 items-center border-t-2 border-b border-t-gold bg-background/95 px-6 backdrop-blur lg:flex">
      <nav aria-label="Breadcrumb" className="flex items-center gap-2 text-sm text-muted-foreground">
        <Link to="/" className="hover:text-foreground">Ariadne</Link>
        {items.map((item, i) => (
          <Fragment key={item.label}>
            <span aria-hidden>/</span>
            {item.to ? <Link to={item.to} className="hover:text-foreground">{item.label}</Link>
              : <span aria-current={i === items.length - 1 ? "page" : undefined} className="font-medium text-foreground">{item.label}</span>}
          </Fragment>
        ))}
      </nav>
    </header>
  );
}
