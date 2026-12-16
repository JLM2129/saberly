import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { isAuthenticated } from '../services/auth';
import './PromoteQuestionPanel.css';

const API_URL = (import.meta.env.VITE_API_URL || 'http://localhost:8001/api').replace(/\/$/, '');

export default function PromoteQuestionPanel() {
  const navigate = useNavigate();

  // ── Estado global ─────────────────────────────────────────────────────
  const [user, setUser] = useState(null);
  const [message, setMessage] = useState({ type: '', text: '' });

  // ── Lista de elegibles ────────────────────────────────────────────────
  const [eligibleQuestions, setEligibleQuestions] = useState([]);
  const [loadingEligible, setLoadingEligible] = useState(false);

  // ── Filtros ───────────────────────────────────────────────────────────
  const [filters, setFilters] = useState({
    sourceType: '' // 'ai', 'institutional', 'imported', ''
  });
  const [searchText, setSearchText] = useState('');

  // ── Promoción ──────────────────────────────────────────────────────────
  const [selectedQuestion, setSelectedQuestion] = useState(null);
  const [promotingId, setPromotingId] = useState(null);
  const [promotionResult, setPromotionResult] = useState(null);
  const [showConfirmation, setShowConfirmation] = useState(false);
  const [confirmationQuestion, setConfirmationQuestion] = useState(null);

  // ── Efectos iniciales ──────────────────────────────────────────────────
  useEffect(() => {
    checkAdminStatus();
  }, []);

  useEffect(() => {
    fetchEligibleQuestions();
  }, [filters, searchText]);

  // ── Autenticación ──────────────────────────────────────────────────────
  const checkAdminStatus = async () => {
    try {
      const token = localStorage.getItem('access_token');
      if (!token) { navigate('/login'); return; }
      const res = await fetch(`${API_URL}/users/profile/`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (res.ok) {
        const data = await res.json();
        setUser(data);
      } else {
        navigate('/login');
      }
    } catch (e) {
      console.error('Error verificando autenticación:', e);
      navigate('/login');
    }
  };

  // ── Cargar preguntas elegibles ────────────────────────────────────────
  const fetchEligibleQuestions = useCallback(async () => {
    setLoadingEligible(true);
    setMessage({ type: '', text: '' });
    try {
      const token = localStorage.getItem('access_token');
      
      const queries = [];

      // Preguntas IA elegibles
      if (!filters.sourceType || filters.sourceType === 'ai') {
        queries.push(
          fetch(`${API_URL}/preguntas/banco-personal/`, {
            headers: { Authorization: `Bearer ${token}` }
          }).then(r => r.json().then(data =>
            (data.results || [])
              .filter(q => q.eligibility_status === 'eligible' && !q.promocionada)
              .map(q => ({ ...q, _source_type: 'ai', _model: 'PreguntaIA', _promote_endpoint: 'preguntas-ia' }))
          )).catch(e => {
            console.warn('Error cargando banco personal:', e);
            return [];
          })
        );
      }

      // Preguntas institucionales elegibles
      if (!filters.sourceType || filters.sourceType === 'institutional') {
        queries.push(
          fetch(`${API_URL}/preguntas/banco/?scope=institutional`, {
            headers: { Authorization: `Bearer ${token}` }
          }).then(r => r.json().then(data =>
            (data.results || [])
              .filter(q => q.eligibility_status === 'eligible')
              .map(q => ({ ...q, _source_type: 'institutional', _model: 'Pregunta', _promote_endpoint: 'preguntas-institucionales' }))
          )).catch(e => {
            console.warn('Error cargando banco institucional:', e);
            return [];
          })
        );
      }

      // Preguntas importadas elegibles
      if (!filters.sourceType || filters.sourceType === 'imported') {
        queries.push(
          fetch(`${API_URL}/preguntas/banco/?scope=general&active=false`, {
            headers: { Authorization: `Bearer ${token}` }
          }).then(r => r.json().then(data =>
            (data.results || [])
              .filter(q => q.eligibility_status === 'eligible')
              .map(q => ({ ...q, _source_type: 'imported', _model: 'Pregunta', _promote_endpoint: 'preguntas-importadas' }))
          )).catch(e => {
            console.warn('Error cargando importadas:', e);
            return [];
          })
        );
      }

      const allResults = await Promise.all(queries);
      let merged = allResults.flat();

      // Filtrar por búsqueda
      if (searchText) {
        merged = merged.filter(q =>
          q.enunciado?.toLowerCase().includes(searchText.toLowerCase())
        );
      }

      setEligibleQuestions(merged);
    } catch (e) {
      console.error('Error cargando elegibles:', e);
      setMessage({ type: 'error', text: 'Error al cargar las preguntas elegibles' });
    } finally {
      setLoadingEligible(false);
    }
  }, [filters, searchText]);

  // ── Seleccionar pregunta ───────────────────────────────────────────────
  const handleSelectQuestion = (question) => {
    setSelectedQuestion(question);
    setPromotionResult(null);
  };

  // ── Solicitar confirmación ────────────────────────────────────────────
  const handlePromoteClick = (question) => {
    setConfirmationQuestion(question);
    setShowConfirmation(true);
  };

  // ── Confirmar promoción ────────────────────────────────────────────────
  const handleConfirmPromotion = async () => {
    if (!confirmationQuestion) return;

    setShowConfirmation(false);
    setPromotingId(confirmationQuestion.id);
    setMessage({ type: '', text: '' });

    try {
      const token = localStorage.getItem('access_token');
      const endpoint = confirmationQuestion._promote_endpoint;
      const qid = confirmationQuestion.id;

      const res = await fetch(
        `${API_URL}/tutor/${endpoint}/${qid}/promocionar/`,
        {
          method: 'POST',
          headers: {
            'Authorization': `Bearer ${token}`,
            'Content-Type': 'application/json'
          }
        }
      );

      if (!res.ok) {
        const errData = await res.json();
        throw new Error(errData.error || errData.detail || 'Error al promover');
      }

      const result = await res.json();
      setPromotionResult({
        success: true,
        question: confirmationQuestion,
        result: result
      });
      setMessage({
        type: 'success',
        text: `Pregunta promovida exitosamente al banco general`
      });

      // Recargar elegibles después de 2 segundos
      setTimeout(() => {
        fetchEligibleQuestions();
        setSelectedQuestion(null);
        setPromotionResult(null);
      }, 2000);
    } catch (e) {
      setMessage({ type: 'error', text: e.message });
      console.error('Error:', e);
      setPromotionResult({
        success: false,
        error: e.message,
        question: confirmationQuestion
      });
    } finally {
      setPromotingId(null);
      setConfirmationQuestion(null);
    }
  };

  return (
    <div className="promote-question-panel">
      <h1>🚀 Panel de Promoción al Banco General</h1>

      {/* Mensaje ────────────────────────────────────────────────────────────*/}
      {message.text && (
        <div className={`message message-${message.type}`}>
          {message.text}
        </div>
      )}

      <div className="panel-container">
        {/* Columna izquierda: Elegibles ────────────────────────────────────────*/}
        <div className="eligible-column">
          <div className="filters-section">
            <h3>Filtros</h3>
            
            <div className="filter-group">
              <label>Origen</label>
              <select
                value={filters.sourceType}
                onChange={(e) => setFilters(prev => ({ ...prev, sourceType: e.target.value }))}
                disabled={loadingEligible}
              >
                <option value="">Todos</option>
                <option value="ai">Preguntas IA</option>
                <option value="institutional">Institucionales</option>
                <option value="imported">Importadas</option>
              </select>
            </div>

            <div className="filter-group">
              <label>Buscar</label>
              <input
                type="text"
                placeholder="Buscar por enunciado..."
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                disabled={loadingEligible}
              />
            </div>
          </div>

          <div className="eligible-list-section">
            <h3>Preguntas Elegibles ({eligibleQuestions.length})</h3>
            
            {loadingEligible && <div className="loading">Cargando...</div>}
            
            {!loadingEligible && eligibleQuestions.length === 0 && (
              <div className="empty">No hay preguntas elegibles para promover</div>
            )}

            <div className="eligible-list">
              {eligibleQuestions.map(question => (
                <div
                  key={`${question._source_type}-${question.id}`}
                  className={`eligible-item ${selectedQuestion?.id === question.id && selectedQuestion?._source_type === question._source_type ? 'selected' : ''}`}
                  onClick={() => handleSelectQuestion(question)}
                >
                  <div className="eligible-header">
                    <span className="source-badge">{question._source_type.toUpperCase()}</span>
                    <span className="status-badge eligible">ELEGIBLE</span>
                  </div>
                  <div className="eligible-enunciado">
                    {question.enunciado?.substring(0, 100)}...
                  </div>
                  <div className="eligible-meta">
                    {question.area?.nombre && <span className="area">{question.area.nombre}</span>}
                    {question.dificultad && <span className="difficulty">{question.dificultad}</span>}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* Columna derecha: Detalles ────────────────────────────────────────*/}
        <div className="details-column">
          {!selectedQuestion ? (
            <div className="empty-state">
              <p>Selecciona una pregunta elegible para promover</p>
            </div>
          ) : (
            <div className="question-details">
              {!promotionResult ? (
                <>
                  <h3>Detalles de la Pregunta</h3>
                  
                  <div className="detail-section">
                    <label>Enunciado:</label>
                    <p>{selectedQuestion.enunciado}</p>
                  </div>

                  {selectedQuestion.imagen_url && (
                    <div className="detail-section">
                      <label>Imagen:</label>
                      <img src={selectedQuestion.imagen_url} alt="Pregunta" className="detail-image" />
                    </div>
                  )}

                  <div className="detail-section">
                    <label>Opciones:</label>
                    <ul className="options-list">
                      {selectedQuestion.opciones?.map((op, idx) => (
                        <li key={idx} className={op.es_correcta ? 'correct' : ''}>
                          {op.es_correcta && <span className="correct-indicator">✓ </span>}
                          {op.texto}
                        </li>
                      ))}
                    </ul>
                  </div>

                  {selectedQuestion.explicacion && (
                    <div className="detail-section">
                      <label>Explicación:</label>
                      <p>{selectedQuestion.explicacion}</p>
                    </div>
                  )}

                  <div className="detail-meta">
                    {selectedQuestion.area && <span>Área: {selectedQuestion.area.nombre}</span>}
                    {selectedQuestion.dificultad && <span>Dificultad: {selectedQuestion.dificultad}</span>}
                    {selectedQuestion.competencia && <span>Competencia: {selectedQuestion.competencia}</span>}
                    <span>Estado: {selectedQuestion.eligibility_status}</span>
                  </div>

                  <button
                    className="btn btn-promote"
                    onClick={() => handlePromoteClick(selectedQuestion)}
                    disabled={promotingId === selectedQuestion.id}
                  >
                    {promotingId === selectedQuestion.id ? '⏳ Promocionando...' : '🚀 Promover al Banco General'}
                  </button>
                </>
              ) : promotionResult.success ? (
                <div className="promotion-success">
                  <h3>✓ ¡Promoción Exitosa!</h3>
                  <div className="success-item">
                    <span className="label">ID de Pregunta Oficial:</span>
                    <span className="value">{promotionResult.result.pregunta_oficial_id}</span>
                  </div>
                  <div className="success-item">
                    <span className="label">Digest de Evaluación:</span>
                    <span className="value small">{promotionResult.result.evaluation_digest}</span>
                  </div>
                  <p className="info-text">Recargando lista de elegibles...</p>
                </div>
              ) : (
                <div className="promotion-error">
                  <h3>✕ Error en Promoción</h3>
                  <p className="error-message">{promotionResult.error}</p>
                  <p className="info-text">Por favor, intenta con otra pregunta</p>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Modal de confirmación ───────────────────────────────────────────────────*/}
      {showConfirmation && confirmationQuestion && (
        <div className="confirmation-modal-backdrop" onClick={() => setShowConfirmation(false)}>
          <div className="confirmation-modal" onClick={(e) => e.stopPropagation()}>
            <h3>Confirmar Promoción</h3>
            <p className="confirmation-question">
              ¿Deseas promover esta pregunta al banco general?
            </p>
            <p className="confirmation-preview">
              "{confirmationQuestion.enunciado.substring(0, 150)}..."
            </p>
            <div className="confirmation-actions">
              <button
                className="btn btn-cancel"
                onClick={() => setShowConfirmation(false)}
                disabled={promotingId !== null}
              >
                Cancelar
              </button>
              <button
                className="btn btn-confirm"
                onClick={handleConfirmPromotion}
                disabled={promotingId !== null}
              >
                {promotingId ? '⏳ Promocionando...' : 'Confirmar'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
