import Link from "next/link";

export default function Brand({ href = "/" }: { href?: string }) {
  return (
    <Link href={href} className="brand" aria-label="ShareBox home">
      <span>Share</span>Box
    </Link>
  );
}
