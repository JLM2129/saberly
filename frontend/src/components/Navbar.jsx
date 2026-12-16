import React, { useState, useEffect } from 'react';
import { NavLink, Link, useNavigate, useLocation } from 'react-router-dom';
import { checkBackendConnection } from '../services/api';
import { isAuthenticated, logout } from '../services/auth';
import { useMode } from '../context/ModeContext';
// import axios from 'axios'; // Eliminado para evitar problemas de dependencias

const API_URL = (import.meta.env.VITE_API_URL || 'http://localhost:8001/api').replace(/\/$/, '');

export default function Navbar() {
    const { isOffline, toggleMode } = useMode();
    const [isConnected, setIsConnected] = useState(null);
    const [isAuth, setIsAuth] = useState(isAuthenticated());
    const [user, setUser] = useState(null);
    const [isTeacher, setIsTeacher] = useState(false);
    const [isContentAdmin, setIsContentAdmin] = useState(false);
    const [profileLoaded, setProfileLoaded] = useState(false);
    const navigate = useNavigate();

    const navLinkStyle = ({ isActive }) => ({
        color: isActive ? 'var(--primary)' : 'var(--text-muted)',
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
        navigate('/login');
    };

    const location = useLocation();
    const isSimulacroRunner = location.pathname.match(/^\/simulacro\/[^\/]+$/);

    if (isSimulacroRunner) {
        return null;
    }

    return (
        <header style={{
            padding: 'var(--spacing-md) var(--spacing-xl)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            position: 'fixed',
            width: '100%',
            top: 0,
            zIndex: 10,
            backdropFilter: 'blur(10px)',
            borderBottom: '1px solid var(--glass-border)'
        }}>
            <Link to="/" style={{ textDecoration: 'none' }}>
                <h2 style={{ fontSize: '1.5rem', fontWeight: '800', letterSpacing: '-0.05em', color: 'var(--text-main)' }}>
                    Saber<span style={{ color: 'var(--primary)' }}>ly</span>
                </h2>
            </Link>
            <nav style={{ display: 'flex', gap: 'var(--spacing-md)', alignItems: 'center' }}>
                <NavLink to="/" style={navLinkStyle} className="nav-item" end>Inicio</NavLink>
                <NavLink to="/simulacros" style={navLinkStyle} className="nav-item">Simulacros</NavLink>
                <NavLink to="/desafios" style={navLinkStyle} className="nav-item">Desafíos</NavLink>
                <NavLink to="/estadisticas" style={navLinkStyle} className="nav-item">Estadísticas</NavLink>

                {/* Mostrar enlace al panel de docentes si el usuario es docente */}
                {isAuth && isTeacher && (
                    <Link
                        to="/teacher-panel"
                        style={{
                            color: 'var(--accent)',
                            fontWeight: '600',
                            padding: '6px 12px',
                            background: 'rgba(168, 85, 247, 0.1)',
                            borderRadius: '6px',
                            border: '1px solid rgba(168, 85, 247, 0.2)'
                        }}
                    >
                        📚 Panel Docente
                    </Link>
                )}

                {isAuth && isContentAdmin && (
                    <Link
                        to="/content-admin"
                        style={{
                            color: 'var(--accent)',
                            fontWeight: '600',
                            padding: '6px 12px',
                            background: 'rgba(59, 130, 246, 0.1)',
                            borderRadius: '6px',
                            border: '1px solid rgba(59, 130, 246, 0.2)'
                        }}
                    >
                        ⚙️ Importador Masivo
                    </Link>
                )}

                <div style={{ width: '1px', height: '20px', background: 'var(--glass-border)', margin: '0 8px' }}></div>

                {isAuth ? (
                    <div style={{ display: 'flex', alignItems: 'center', gap: '15px' }}>
                        <Link to="/perfil" 
                            style={{ 
                                textAlign: 'right', 
                                display: 'flex', 
                                flexDirection: 'column',
                                textDecoration: 'none',
                                padding: '4px 8px',
                                borderRadius: 'var(--radius-sm)',
                                transition: 'background 0.2s ease',
                                cursor: 'pointer'
                            }}
                            onMouseEnter={(e) => e.currentTarget.style.background = 'rgba(255,255,255,0.05)'}
                            onMouseLeave={(e) => e.currentTarget.style.background = 'transparent'}
                        >
                            <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                {user?.avatar_url ? (
                                    <img
                                        src={user.avatar_url}
                                        alt="Avatar"
                                        style={{ width: '36px', height: '36px', borderRadius: '50%', objectFit: 'cover', border: '1px solid rgba(255,255,255,0.2)' }}
                                    />
                                ) : (
                                    <div style={{ width: '36px', height: '36px', borderRadius: '50%', background: 'rgba(255,255,255,0.08)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--text-main)', fontWeight: '700' }}>
                                        {user?.full_name ? user.full_name[0].toUpperCase() : 'U'}
                                    </div>
                                )}
                                <div style={{ display: 'flex', flexDirection: 'column' }}>
                                    <span style={{ fontSize: '0.85rem', fontWeight: '700', color: 'var(--primary)' }}>
                                        {user?.full_name || user?.email?.split('@')[0] || 'Usuario'}
                                    </span>
                                    <span style={{ fontSize: '0.65rem', color: 'var(--text-muted)', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                                        {profileLoaded && (isContentAdmin ? '⚙️ Admin Contenido' : isTeacher ? '👨‍🏫 Docente' : '🎓 Estudiante')}
                                    </span>
                                </div>
                            </div>
                        </Link>
                        <button
                            onClick={handleLogout}
                            style={{
                                background: 'rgba(255,255,255,0.05)',
                                border: '1px solid rgba(255,255,255,0.1)',
                                color: 'var(--text-muted)',
                                cursor: 'pointer',
                                fontWeight: '500',
                                padding: '6px 12px',
                                borderRadius: '6px',
                                fontSize: '0.8rem'
                            }}
                        >
                            Cerrar Sesión
                        </button>
                    </div>
                ) : (
                    <>
                        <Link to="/login" style={{ color: 'var(--text-muted)', fontWeight: '500' }}>Ingresar</Link>
                        <Link to="/registro" className="btn-primary" style={{
                            padding: '8px 16px',
                            fontSize: '0.85rem',
                            textDecoration: 'none'
                        }}>
                            Registrarse
                        </Link>
                    </>
                )}

                {/* Status Indicator */}
                <div
                    onClick={() => toggleMode()}
                    style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '8px',
                        background: isOffline ? 'rgba(234, 179, 8, 0.1)' : 'var(--bg-card)',
                        padding: '4px 12px',
                        borderRadius: '20px',
                        border: `1px solid ${isOffline ? '#eab308' : 'var(--border-subtle)'}`,
                        fontSize: '0.8rem',
                        color: isOffline ? '#eab308' : 'var(--text-muted)',
                        marginLeft: '8px',
                        cursor: 'pointer'
                    }}
                    title={isOffline ? "Cambiar a Modo Online" : "Cambiar a Modo Offline"}
                >
                    <span style={{
                        width: '8px',
                        height: '8px',
                        borderRadius: '50%',
                        backgroundColor: isOffline ? '#eab308' : (isConnected === true ? '#22c55e' : (isConnected === false ? '#ef4444' : '#eab308')),
                        boxShadow: (isConnected === true && !isOffline) ? '0 0 8px #22c55e' : 'none'
                    }}></span>
                    {isOffline ? 'Modo Offline ⚡' : (isConnected === true ? 'Online' : (isConnected === false ? 'Offline' : 'Conectando...'))}
                </div>
            </nav>
        </header>
    );
}

