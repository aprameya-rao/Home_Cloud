import Link from "next/link";

export default function NotFound() {
  return (
    <main className="state" style={{ minHeight: "70vh", alignContent: "center" }}>
      <h1>Page not found</h1>
      <p>That page does not exist.</p>
      <Link className="btn" href="/">
        Back to overview
      </Link>
    </main>
  );
}
