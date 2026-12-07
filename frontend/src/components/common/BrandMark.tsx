/** BidTrust logo mark: a "B" built from two stacked document tabs. */
export default function BrandMark({ className = 'h-8 w-8' }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} role="img" aria-label="BidTrust">
      <rect x="1" y="1" width="30" height="30" rx="9" fill="#C8F2B5" stroke="#26372D" strokeWidth="1.8" />
      <path d="M10.5 8.5h6.2a3.9 3.9 0 0 1 0 7.8h-6.2zM10.5 16.3h7.2a3.9 3.9 0 0 1 0 7.8h-7.2z" fill="#fff" stroke="#192820" strokeWidth="2" strokeLinejoin="round" />
    </svg>
  );
}
