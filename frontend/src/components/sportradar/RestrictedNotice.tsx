export function RestrictedNotice() {
  return (
    <div className="admin-restricted" role="note">
      <p className="admin-restricted__label">Restricted trial data</p>
      <p className="admin-restricted__body">
        Trial terms allow internal evaluation only. Do not show these values to anyone else.
      </p>
    </div>
  );
}
