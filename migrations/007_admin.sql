-- Who may use the admin pages. NULL: a normal member. 'admin': an admin. 'super': the one super admin,
-- who can also appoint admins. 'super' is only ever set by a server command, never from the site.
ALTER TABLE users ADD COLUMN admin TEXT CHECK (admin IN ('admin', 'super'));
CREATE UNIQUE INDEX one_super_admin ON users(admin) WHERE admin = 'super';
