import Brand from "@/components/Brand";
import Voucher from "@/components/Voucher";

/** Sign-in, sign-up, invite and request pages: the form on white, context on a grey panel. */
export default function AuthShell({
  title,
  text,
  children,
}: {
  title: string;
  text: string;
  children: React.ReactNode;
}) {
  return (
    <div className="authwrap">
      <main className="auth">
        <Brand />
        <div className="auth-body">{children}</div>
      </main>
      <aside className="authside" aria-label="About ShareBox">
        <div className="authside-in">
          <h2>{title}</h2>
          <p>{text}</p>
          <Voucher compact />
          <ul className="plain">
            <li><b>A hard cap.</b> Every share has a dollar limit and an end time.</li>
            <li><b>Keys stay private.</b> The owner&apos;s key is encrypted and never shown.</li>
            <li><b>Prompts stay private.</b> Owners see costs, never content.</li>
          </ul>
        </div>
      </aside>
    </div>
  );
}
