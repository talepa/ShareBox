/** Technical drawing of one request: guest tool → ShareBox checks → provider, and back. */
export default function Mechanism() {
  return (
    <figure className="drawing">
      <div className="scroll">
        <svg
          viewBox="0 0 1000 330"
          role="img"
          aria-label="The guest's coding tool sends a request with its guest key to ShareBox. ShareBox checks the key, the grant's time and model rules and the rate limit, and reserves the worst-case cost. It then calls the AI provider with the owner's key, streams the answer back, and charges only the real cost."
        >
          <defs>
            <marker id="mh" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9" orient="auto-start-reverse">
              <path d="M0 0L10 5L0 10z" fill="currentColor" />
            </marker>
          </defs>

          <g fill="none" stroke="currentColor" strokeWidth="2">
            <rect x="1" y="70" width="200" height="150" />
            <rect x="799" y="70" width="200" height="150" />
          </g>
          <rect x="320" y="20" width="360" height="290" fill="#ffe600" stroke="#111" strokeWidth="2" />

          <g stroke="currentColor" strokeWidth="2" fill="none" markerEnd="url(#mh)">
            <line x1="201" y1="115" x2="316" y2="115" />
            <line x1="680" y1="115" x2="795" y2="115" />
            <line x1="799" y1="180" x2="684" y2="180" />
            <line x1="320" y1="180" x2="205" y2="180" />
          </g>

          <g fill="currentColor" fontSize="16">
            <text x="20" y="108" fontWeight="700" fontSize="19">Their coding tool</text>
            <text x="20" y="134">Claude Code, Codex,</text>
            <text x="20" y="156">Cursor, Aider…</text>
            <text x="818" y="108" fontWeight="700" fontSize="19">AI provider</text>
            <text x="818" y="134">OpenAI, Anthropic</text>
            <text x="818" y="156">or Google</text>

            <text x="214" y="104" fontSize="14">guest key</text>
            <text x="214" y="200" fontSize="14">answer</text>
            <text x="692" y="104" fontSize="14">your key</text>
            <text x="692" y="200" fontSize="14">answer + usage</text>
          </g>

          <g fill="#111" fontSize="16">
            <text x="342" y="58" fontWeight="700" fontSize="22">ShareBox</text>
            <text x="342" y="98">Key valid?</text>
            <text x="342" y="124">Grant active, time left?</text>
            <text x="342" y="150">Model allowed, under rate limit?</text>
            <text x="342" y="176">Reserve the worst-case cost</text>
            <line x1="342" y1="196" x2="658" y2="196" stroke="#111" strokeWidth="1.5" />
            <text x="342" y="226">After the answer:</text>
            <text x="342" y="252">charge the real cost,</text>
            <text x="342" y="278">release the rest</text>
          </g>
        </svg>
      </div>
      <figcaption>
        Your key is decrypted inside ShareBox for the length of one request and never leaves it. The guest&apos;s
        key only works against ShareBox, so revoking it takes effect on their very next request.
      </figcaption>
    </figure>
  );
}
