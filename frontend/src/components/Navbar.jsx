import React, { useState, useEffect, useRef } from 'react';
import { NavLink, Link, useNavigate, useLocation } from 'react-router-dom';
import { checkBackendConnection } from '../services/api';
import { isAuthenticated, logout } from '../services/auth';
import { useMode } from '../context/ModeContext';
import './Navbar.css';
// import axios from 'axios'; // Eliminado para evitar problemas de dependencias

const API_URL = (import.meta.env.VITE_API_URL || 'http://localhost:8001/api').replace(/\/$/, '');

const luminance = (hex) => {
    const channels = hex.trim().replace('#', '').match(/.{2}/g) || [];
    const [r, g, b] = channels.map((channel) => {
        const value = parseInt(channel, 16) / 255;
        return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};

const contrast = (a, b) => {
    const [dark, light] = [luminance(a), luminance(b)].sort((x, y) => x - y);
    return (light + 0.05) / (dark + 0.05);
};

// Marca solo los colores del tema activo que no alcanzan 4.5:1; Navbar.css los corrige.
const contrastClasses = () => {
    const styles = getComputedStyle(document.documentElement);
    const [background, primary, accent] = ['--bg-app', '--primary', '--accent']
        .map((name) => styles.getPropertyValue(name));
    return [
        contrast(primary, background) < 4.5 && ' site-header--low-primary',
        contrast(accent, background) < 4.5 && ' site-header--low-accent',
        contrast('#eab308', background) < 4.5 && ' site-header--low-warning',
        contrast('#ffffff', primary) < 4.5 && ' site-header--bright-primary',
    ].filter(Boolean).join('');
};

export default function Navbar() {
    const { isOffline, toggleMode } = useMode();
    const [isConnected, setIsConnected] = useState(null);
    const [isAuth, setIsAuth] = useState(isAuthenticated());
    const [user, setUser] = useState(null);
    const [isTeacher, setIsTeacher] = useState(false);
    const [isContentAdmin, setIsContentAdmin] = useState(false);
    const [profileLoaded, setProfileLoaded] = useState(false);
    const [menuOpen, setMenuOpen] = useState(false);
    const menuToggleRef = useRef(null);
    const [contrastFixes, setContrastFixes] = useState('');
    const navigate = useNavigate();

    // El tema se aplica como variables CSS en <html> y puede cambiar sin recargar.
    useEffect(() => {
        const update = () => setContrastFixes(contrastClasses());
        update();
        const observer = new MutationObserver(update);
        observer.observe(document.documentElement, { attributes: true, attributeFilter: ['style'] });
        return () => observer.disconnect();
    }, []);

    const navLinkStyle = ({ isActive }) => ({
        color: isActive ? 'var(--nav-active)' : 'var(--text-muted)',
        fontWeight: isActive ? '700' : '500',
        textDecoration: 'none',
        transition: 'all 0.2s ease'
    });

    useEffect(() => {
        if (!isOffline) {
            checkBackendConnection().then(setIsConnected);
        } else {
            setIsConnected(false);
        }

        const authStatus = isAuthenticated();
        setIsAuth(authStatus);

        if (!isOffline && authStatus) {
            import('../offline/offlineService').then(module => {
                module.syncOfflineResults();
            });
        }
    }, [isOffline]);

    // El perfil se carga con el token, independientemente del modo online/offline.
    useEffect(() => {
        const token = localStorage.getItem('access_token');
        if (!isAuth || !token) {
            setUser(null);
            setIsTeacher(false);
            setIsContentAdmin(false);
            setProfileLoaded(false);
            return undefined;
        }

        let cancelled = false;
        setProfileLoaded(false);
        fetch(`${API_URL}/users/profile/`, {
            headers: { 'Authorization': `Bearer ${token}` }
        })
            .then(response => {
                if (response.status === 401) {
                    // Sesión expirada o token inválido: no mostrar rol ni enlaces privados.
                    throw Object.assign(new Error('Sesión no válida'), { unauthorized: true });
                }
                if (!response.ok) {
                    throw new Error(`Perfil no disponible (HTTP ${response.status})`);
                }
                return response.json();
            })
            .then(data => {
                if (cancelled) return;
                setUser(data);
                setIsTeacher(data.is_teacher || false);
                setIsContentAdmin(data.is_content_admin || false);
                setProfileLoaded(true);
            })
            .catch(error => {
                if (cancelled) return;
                if (error.unauthorized) {
                    setIsAuth(false);
                }
                setUser(null);
                setIsTeacher(false);
                setIsContentAdmin(false);
                setProfileLoaded(false);
                console.error('Error cargando perfil:', error);
            });

        return () => {
            cancelled = true;
        };
    }, [isAuth]);

    useEffect(() => {
        const handleUserProfileUpdated = (event) => {
            const updatedData = event.detail || {};
            setUser(prev => ({ ...prev, ...updatedData }));
            if (updatedData.is_teacher !== undefined) {
                setIsTeacher(updatedData.is_teacher);
            }
            if (updatedData.is_content_admin !== undefined) {
                setIsContentAdmin(updatedData.is_content_admin);
            }
        };

        window.addEventListener('userProfileUpdated', handleUserProfileUpdated);
        return () => {
            window.removeEventListener('userProfileUpdated', handleUserProfileUpdated);
        };
    }, []);

    const handleLogout = () => {
        logout();
        setIsAuth(false);
        setIsTeacher(false);
        setIsContentAdmin(false);
        setUser(null);
        setMenuOpen(false);
        navigate('/login');
    };

    const location = useLocation();
    const isSimulacroRunner = location.pathname.match(/^\/simulacro\/[^\/]+$/);

    useEffect(() => {
        setMenuOpen(false);
    }, [location.pathname]);

    useEffect(() => {
        if (!menuOpen) return undefined;
        const handleKeyDown = (event) => {
            if (event.key === 'Escape') {
                setMenuOpen(false);
                menuToggleRef.current?.focus();
            }
        };
        document.addEventListener('keydown', handleKeyDown);
        return () => document.removeEventListener('keydown', handleKeyDown);
    }, [menuOpen]);

    // Al elegir un enlace del panel colapsado se cierra y el foco vuelve al botón de menú.
    const handleMenuClick = (event) => {
        if (menuOpen && event.target.closest('a')) {
            setMenuOpen(false);
            menuToggleRef.current?.focus();
        }
    };

    // Si el foco sale de la cabecera con el panel abierto, se cierra para no taparlo.
    const handleHeaderBlur = (event) => {
        if (menuOpen && event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) {
            setMenuOpen(false);
        }
    };

    if (isSimulacroRunner) {
        return null;
    }

    const displayName = user?.full_name || user?.email?.split('@')[0] || 'Usuario';
    // Administradores y docentes tienen más enlaces y necesitan un escritorio más compacto.
    const roleClass = !isAuth ? '' : isContentAdmin ? ' site-header--admin' : isTeacher ? ' site-header--teacher' : '';

    return (
        <header className={`site-header${roleClass}${contrastFixes}`} onBlur={handleHeaderBlur}>
            <Link to="/" className="site-logo" onClick={() => setMenuOpen(false)}>
                <h2>
                    Saber<span>ly</span>
                </h2>
            </Link>
            <button
                type="button"
                ref={menuToggleRef}
                className="site-menu-toggle"
                aria-label="Menú"
                aria-expanded={menuOpen}
                aria-controls="site-nav"
                onClick={() => setMenuOpen(open => !open)}
            >
                <span aria-hidden="true">{menuOpen ? '✕' : '☰'}</span>
            </button>
            {menuOpen && (
                <div className="site-menu-backdrop" aria-hidden="true" onClick={() => setMenuOpen(false)}></div>
            )}
            <nav
                id="site-nav"
                className={`site-nav${menuOpen ? ' is-open' : ''}`}
                aria-label="Principal"
                onClick={handleMenuClick}
            >
                <NavLink to="/" style={navLinkStyle} className="nav-item site-nav__link" end>Inicio</NavLink>
                <NavLink to="/simulacros" style={navLinkStyle} className="nav-item site-nav__link">Simulacros</NavLink>
                <NavLink to="/desafios" style={navLinkStyle} className="nav-item site-nav__link">Desafíos</NavLink>
                <NavLink to="/estadisticas" style={navLinkStyle} className="nav-item site-nav__link">Estadísticas</NavLink>

                {/* Mostrar enlace al panel de docentes si el usuario es docente */}
                {isAuth && isTeacher && (
                    <Link to="/teacher-panel" className="site-nav__link site-nav__role site-nav__role--teacher">
                        📚 Panel Docente
                    </Link>
                )}

                {isAuth && isContentAdmin && (
                    <Link to="/content-admin" className="site-nav__link site-nav__role site-nav__role--admin">
                        ⚙️ Importador Masivo
                    </Link>
                )}

                <div className="site-nav__divider" aria-hidden="true"></div>

                {isAuth ? (
                    <div className="site-nav__account">
                        <Link to="/perfil" className="site-nav__profile" title={displayName}>
                            {user?.avatar_url ? (
                                <img src={user.avatar_url} alt="Avatar" className="site-nav__avatar" />
                            ) : (
                                <div className="site-nav__avatar site-nav__avatar--initial" aria-hidden="true">
                                    {user?.full_name ? user.full_name[0].toUpperCase() : 'U'}
                                </div>
                            )}
                            <div className="site-nav__identity">
                                <span className="site-nav__name">{displayName}</span>
                                <span className="site-nav__role-label">
                                    {profileLoaded && (isContentAdmin ? '⚙️ Admin Contenido' : isTeacher ? '👨‍🏫 Docente' : '🎓 Estudiante')}
                                </span>
                            </div>
                        </Link>
                        <button type="button" className="site-nav__logout" onClick={handleLogout}>
                            Cerrar Sesión
                        </button>
                    </div>
                ) : (
                    <>
                        <Link to="/login" className="site-nav__link site-nav__login">Ingresar</Link>
                        <Link to="/registro" className="btn-primary site-nav__register">
                            Registrarse
                        </Link>
                    </>
                )}

                {/* Status Indicator */}
                <button
                    type="button"
                    onClick={() => toggleMode()}
                    className={`site-nav__status${isOffline ? ' is-offline' : ''}`}
                    title={isOffline ? "Cambiar a Modo Online" : "Cambiar a Modo Offline"}
                >
                    <span
                        className="site-nav__status-dot"
                        aria-hidden="true"
                        style={{
                            backgroundColor: isOffline ? '#eab308' : (isConnected === true ? '#22c55e' : (isConnected === false ? '#ef4444' : '#eab308')),
                            boxShadow: (isConnected === true && !isOffline) ? '0 0 8px #22c55e' : 'none'
                        }}
                    ></span>
                    {isOffline ? 'Modo Offline ⚡' : (isConnected === true ? 'Online' : (isConnected === false ? 'Offline' : 'Conectando...'))}
                </button>
            </nav>
        </header>
    );
}

