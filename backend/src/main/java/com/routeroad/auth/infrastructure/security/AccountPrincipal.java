package com.routeroad.auth.infrastructure.security;

import com.routeroad.shared.infrastructure.entity.AppUserEntity;
import java.util.Collection;
import java.util.List;
import java.util.UUID;
import org.springframework.security.core.CredentialsContainer;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.userdetails.UserDetails;

/** UUID остаётся идентичностью сессии даже при изменении метаданных профиля. */
public final class AccountPrincipal implements UserDetails, CredentialsContainer {
    private final UUID accountId;
    private final String login;
    private String password;
    private final boolean enabled;
    private final List<GrantedAuthority> authorities;

    public AccountPrincipal(AppUserEntity user) {
        accountId = user.getId();
        login = user.getLogin();
        password = user.getPasswordHash();
        enabled = user.isEnabled();
        authorities = List.of(new SimpleGrantedAuthority("ROLE_" + user.getRole().name()));
    }

    public UUID accountId() {
        return accountId;
    }

    @Override
    public String getUsername() {
        return login;
    }

    @Override
    public String getPassword() {
        return password;
    }

    @Override
    public boolean isEnabled() {
        return enabled;
    }

    @Override
    public Collection<? extends GrantedAuthority> getAuthorities() {
        return authorities;
    }

    @Override
    public void eraseCredentials() {
        password = null;
    }
}
