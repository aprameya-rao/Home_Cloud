import Link from "next/link";
import { breadcrumbs } from "@/lib/paths";

export function Breadcrumbs({
  path,
  rootLabel,
  hrefFor,
}: {
  path: string;
  rootLabel: string;
  hrefFor: (path: string) => string;
}) {
  const crumbs = breadcrumbs(path, rootLabel);
  return (
    <nav className="crumbs" aria-label="Breadcrumb">
      <ol>
        {crumbs.map((c, i) => (
          <li key={c.path}>
            {i === crumbs.length - 1 ? (
              <span aria-current="page" title={c.name}>
                {c.name}
              </span>
            ) : (
              <Link href={hrefFor(c.path)} title={c.name}>
                {c.name}
              </Link>
            )}
          </li>
        ))}
      </ol>
    </nav>
  );
}
