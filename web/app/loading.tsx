export default function Loading() {
  return (
    <div className="space-y-5" aria-busy="true" aria-label="Loading Mergepath dashboard">
      <div className="skeleton h-9 w-44" />
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {[0, 1, 2, 3].map((item) => (
          <div key={item} className="skeleton h-28" />
        ))}
      </div>
      <div className="skeleton h-72" />
    </div>
  );
}
