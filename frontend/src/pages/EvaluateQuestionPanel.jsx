import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { isAuthenticated } from '../services/auth';
import './EvaluateQuestionPanel.css';

const API_URL = (import.meta.env.VITE_API_URL || 'http://localhost:8001/api').replace(/\/$/, '');

const DIMENSION_LABELS = {
  'approved': { label: 'Aprobado', color: '#4CAF50', icon: '✓' },
  'rejected': { label: 'Rechazado', color: '#f44336', icon: '✕' },
  'review': { label: 'Requiere Revisión', color: '#FFC107', icon: '!' }
};

export default function EvaluateQuestionPanel() {
  const navigate = useNavigate();

  // ── Estado global ─────────────────────────────────────────────────────
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState({ type: '', text: '' });

  // ── Listado de candidatos ──────────────────────────────────────────────
  const [candidates, setCandidates] = useState([]);
  const [loadingCandidates, setLoadingCandidates] = useState(false);

  // ── Filtros y búsqueda ────────────────────────────────────────────────
  const [filters, setFilters] = useState({
    sourceType: '', // 'ai', 'institutional', 'imported', ''
    evaluationStatus: '' // '', 'pending', 'eligible', 'review', 'rejected'
  });
  const [searchText, setSearchText] = useState('');

  // ── Evaluación ────────────────────────────────────────────────────────
  const [selectedQuestion, setSelectedQuestion] = useState(null);
  const [evaluating, setEvaluating] = useState(false);
  const [evaluationForm, setEvaluationForm] = useState({
    resultado_determinista: 'review',
    resultado_pedagogico: 'review',
    resultado_curricular: 'review',
    decision: 'review',
    razones: [],
    incertidumbres: []
  });
  const [evaluationResult, setEvaluationResult] = useState(null);

  // ── Areas ──────────────────────────────────────────────────────────────
  const [areas, setAreas] = useState([]);

  // ── Efectos iniciales ──────────────────────────────────────────────────
  useEffect(() => {
    checkAdminStatus();
    fetchAreas();
  }, []);

  useEffect(() => {
    fetchCandidates();
  }, [filters]);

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
        // No es obligatorio ser is_admin, el backend hará la validación
        // pero verificamos si es admin o content_admin
        setUser(data);
      } else {
        navigate('/login');
      }
    } catch (e) {
      console.error('Error verificando autenticación:', e);
      navigate('/login');
    }
  };

  // ── Cargar áreas ───────────────────────────────────────────────────────
  const fetchAreas = async () => {
    try {
      const res = await fetch(`${API_URL}/preguntas/areas/`);
      if (res.ok) {
        setAreas(await res.json());
      }
    } catch (e) {
      console.error('Error cargando áreas:', e);
    }
  };

  // ── Cargar candidatos ──────────────────────────────────────────────────
  const fetchCandidates = useCallback(async () => {
    setLoadingCandidates(true);
    setMessage({ type: '', text: '' });
    try {
      const token = localStorage.getItem('access_token');
      
      // Construir URLs de consulta
      const queries = [];

      // Preguntas IA personales
      if (!filters.sourceType || filters.sourceType === 'ai') {
        queries.push(
          fetch(`${API_URL}/preguntas/banco-personal/`, {
            headers: { Authorization: `Bearer ${token}` }
          }).then(r => r.json().then(data => 
            (data.results || []).map(q => ({ ...q, _source_type: 'ai', _model: 'PreguntaIA' }))
          )).catch(e => {
            console.warn('Error cargando banco personal:', e);
            return [];
          })
        );
      }

      // Preguntas institucionales
      if (!filters.sourceType || filters.sourceType === 'institutional') {
        queries.push(
          fetch(`${API_URL}/preguntas/banco/?scope=institutional`, {
            headers: { Authorization: `Bearer ${token}` }
          }).then(r => r.json().then(data =>
            (data.results || []).map(q => ({ ...q, _source_type: 'institutional', _model: 'Pregunta' }))
          )).catch(e => {
            console.warn('Error cargando banco institucional:', e);
            return [];
          })
        );
      }

      // Preguntas importadas (general inactive)
      if (!filters.sourceType || filters.sourceType === 'imported') {
        queries.push(
          fetch(`${API_URL}/preguntas/banco/?scope=general&active=false`, {
            headers: { Authorization: `Bearer ${token}` }
          }).then(r => r.json().then(data =>
            (data.results || []).map(q => ({ ...q, _source_type: 'imported', _model: 'Pregunta' }))
          )).catch(e => {
            console.warn('Error cargando importadas:', e);
            return [];
          })
        );
      }

      const allResults = await Promise.all(queries);
      let merged = allResults.flat();

      // Filtrar por estado de evaluación
      if (filters.evaluationStatus) {
        merged = merged.filter(q => q.eligibility_status === filters.evaluationStatus);
      }

      // Filtrar por búsqueda
      if (searchText) {
        merged = merged.filter(q =>
          q.enunciado?.toLowerCase().includes(searchText.toLowerCase())
        );
      }

      setCandidates(merged);
    } catch (e) {
      console.error('Error cargando candidatos:', e);
      setMessage({ type: 'error', text: 'Error al cargar las preguntas candidatas' });
    } finally {
      setLoadingCandidates(false);
    }
  }, [filters, searchText]);

  // ── Seleccionar pregunta ───────────────────────────────────────────────
  const handleSelectQuestion = (question) => {
    setSelectedQuestion(question);
    setEvaluationResult(null);
    setEvaluationForm({
      resultado_determinista: 'review',
      resultado_pedagogico: 'review',
      resultado_curricular: 'review',
      decision: 'review',
      razones: [],
      incertidumbres: []
    });
  };

  // ── Cambiar campo de evaluación ────────────────────────────────────────
  const handleEvaluationChange = (field, value) => {
    setEvaluationForm(prev => ({ ...prev, [field]: value }));
  };

  // ── Enviar evaluación ──────────────────────────────────────────────────
  const handleSubmitEvaluation = async () => {
    if (!selectedQuestion) return;

    setEvaluating(true);
    setMessage({ type: '', text: '' });

    try {
      const token = localStorage.getItem('access_token');
      
      // Determinar source_type para la URL
      const sourceType = selectedQuestion._source_type;
      const qid = selectedQuestion.id;

      const payload = {
        resultado_determinista: evaluationForm.resultado_determinista,
        resultado_pedagogico: evaluationForm.resultado_pedagogico,
        resultado_curricular: evaluationForm.resultado_curricular,
        decision: evaluationForm.decision,
        razones: evaluationForm.razones,
        incertidumbres: evaluationForm.incertidumbres
      };

      const res = await fetch(
        `${API_URL}/tutor/preguntas/${sourceType}/${qid}/evaluar/`,
        {
          method: 'POST',
          headers: {
            'Authorization': `Bearer ${token}`,
            'Content-Type': 'application/json'
          },
          body: JSON.stringify(payload)
        }
      );

      if (!res.ok) {
        const errData = await res.json();
        throw new Error(errData.error || errData.detail || 'Error al evaluar');
      }

      const result = await res.json();
      setEvaluationResult(result);
      setMessage({
        type: 'success',
        text: `Evaluación completada. Estado: ${result.decision}`
      });

      // Recargar candidatos después de 2 segundos
      setTimeout(() => {
        fetchCandidates();
        setSelectedQuestion(null);
        setEvaluationResult(null);
      }, 2000);
    } catch (e) {
      setMessage({ type: 'error', text: e.message });
      console.error('Error:', e);
    } finally {
      setEvaluating(false);
    }
  };

  // ── Renderizado de dimensión ───────────────────────────────────────────
  const renderDimensionSelector = (label, field) => (
    <div className="evaluation-dimension">
      <label>{label}</label>
      <div className="dimension-options">
        {Object.entries(DIMENSION_LABELS).map(([value, { label: lbl, color, icon }]) => (
          <button
            key={value}
            className={`dimension-btn ${evaluationForm[field] === value ? 'active' : ''}`}
            style={evaluationForm[field] === value ? { backgroundColor: color } : {}}
            onClick={() => handleEvaluationChange(field, value)}
            disabled={evaluating}
          >
            <span className="icon">{icon}</span>
            <span>{lbl}</span>
          </button>
        ))}
      </div>
    </div>
  );

  return (
    <div className="evaluate-question-panel">
      <h1>🎓 Panel de Evaluación Integral</h1>

      {/* Mensaje ────────────────────────────────────────────────────────────*/}
      {message.text && (
        <div className={`message message-${message.type}`}>
          {message.text}
        </div>
      )}

      <div className="panel-container">
        {/* Columna izquierda: Candidatos ──────────────────────────────────────*/}
        <div className="candidates-column">
          <div className="filters-section">
            <h3>Filtrar Candidatos</h3>
            
            <div className="filter-group">
              <label>Origen</label>
              <select
                value={filters.sourceType}
                onChange={(e) => setFilters(prev => ({ ...prev, sourceType: e.target.value }))}
                disabled={loadingCandidates}
              >
                <option value="">Todos</option>
                <option value="ai">Preguntas IA</option>
                <option value="institutional">Institucionales</option>
                <option value="imported">Importadas</option>
              </select>
            </div>

            <div className="filter-group">
              <label>Estado</label>
              <select
                value={filters.evaluationStatus}
                onChange={(e) => setFilters(prev => ({ ...prev, evaluationStatus: e.target.value }))}
                disabled={loadingCandidates}
              >
                <option value="">Todos</option>
                <option value="pending">Pendiente</option>
                <option value="eligible">Elegible</option>
                <option value="review">Revisión</option>
                <option value="rejected">Rechazado</option>
              </select>
            </div>

            <div className="filter-group">
              <label>Buscar</label>
              <input
                type="text"
                placeholder="Buscar por enunciado..."
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                disabled={loadingCandidates}
              />
            </div>
          </div>

          <div className="candidates-list-section">
            <h3>Candidatos ({candidates.length})</h3>
            
            {loadingCandidates && <div className="loading">Cargando...</div>}
            
            {!loadingCandidates && candidates.length === 0 && (
              <div className="empty">No hay candidatos para evaluar</div>
            )}

            <div className="candidates-list">
              {candidates.map(question => (
                <div
                  key={`${question._source_type}-${question.id}`}
                  className={`candidate-item ${selectedQuestion?.id === question.id && selectedQuestion?._source_type === question._source_type ? 'selected' : ''}`}
                  onClick={() => handleSelectQuestion(question)}
                >
                  <div className="candidate-header">
                    <span className="source-badge">{question._source_type.toUpperCase()}</span>
                    <span className="status-badge" style={{
                      backgroundColor:
                        question.eligibility_status === 'eligible' ? '#4CAF50' :
                        question.eligibility_status === 'rejected' ? '#f44336' :
                        question.eligibility_status === 'review' ? '#FFC107' : '#9E9E9E'
                    }}>
                      {question.eligibility_status || 'pending'}
                    </span>
                  </div>
                  <div className="candidate-enunciado">
                    {question.enunciado?.substring(0, 100)}...
                  </div>
                  <div className="candidate-meta">
                    {question.area?.nombre && <span className="area">{question.area.nombre}</span>}
                    {question.dificultad && <span className="difficulty">{question.dificultad}</span>}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* Columna derecha: Evaluación ────────────────────────────────────────*/}
        <div className="evaluation-column">
          {!selectedQuestion ? (
            <div className="empty-state">
              <p>Selecciona una pregunta para comenzar la evaluación</p>
            </div>
          ) : (
            <div className="evaluation-section">
              <div className="question-preview">
                <h3>Pregunta Seleccionada</h3>
                <div className="preview-item">
                  <label>Enunciado:</label>
                  <p>{selectedQuestion.enunciado}</p>
                </div>

                {selectedQuestion.imagen_url && (
                  <div className="preview-item">
                    <label>Imagen:</label>
                    <img src={selectedQuestion.imagen_url} alt="Pregunta" className="preview-image" />
                  </div>
                )}

                <div className="preview-item">
                  <label>Opciones:</label>
                  <ul>
                    {selectedQuestion.opciones?.map((op, idx) => (
                      <li key={idx} className={op.es_correcta ? 'correct' : ''}>
                        {op.es_correcta && <span className="correct-indicator">✓ </span>}
                        {op.texto}
                      </li>
                    ))}
                  </ul>
                </div>

                {selectedQuestion.explicacion && (
                  <div className="preview-item">
                    <label>Explicación:</label>
                    <p>{selectedQuestion.explicacion}</p>
                  </div>
                )}

                <div className="preview-meta">
                  {selectedQuestion.area && <span>Área: {selectedQuestion.area.nombre}</span>}
                  {selectedQuestion.dificultad && <span>Dificultad: {selectedQuestion.dificultad}</span>}
                  {selectedQuestion.competencia && <span>Competencia: {selectedQuestion.competencia}</span>}
                  {selectedQuestion.eligibility_status && <span>Estado: {selectedQuestion.eligibility_status}</span>}
                </div>
              </div>

              {!evaluationResult ? (
                <div className="evaluation-form">
                  <h3>Evaluación Integral</h3>

                  {renderDimensionSelector('Evaluación Determinista', 'resultado_determinista')}
                  {renderDimensionSelector('Evaluación Pedagógica', 'resultado_pedagogico')}
                  {renderDimensionSelector('Evaluación Curricular', 'resultado_curricular')}

                  <div className="evaluation-dimension">
                    <label>Decisión General</label>
                    <div className="dimension-options">
                      {['approved', 'rejected', 'review'].map(value => (
                        <button
                          key={value}
                          className={`dimension-btn ${evaluationForm.decision === value ? 'active' : ''}`}
                          style={evaluationForm.decision === value ? { backgroundColor: DIMENSION_LABELS[value].color } : {}}
                          onClick={() => handleEvaluationChange('decision', value)}
                          disabled={evaluating}
                        >
                          <span className="icon">{DIMENSION_LABELS[value].icon}</span>
                          <span>{DIMENSION_LABELS[value].label}</span>
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="form-group">
                    <label>Razones (opcional)</label>
                    <textarea
                      placeholder="Ingresa razones de la evaluación..."
                      value={evaluationForm.razones.join('\n')}
                      onChange={(e) => handleEvaluationChange('razones', e.target.value.split('\n').filter(r => r))}
                      disabled={evaluating}
                      rows="3"
                    />
                  </div>

                  <button
                    className="btn btn-submit"
                    onClick={handleSubmitEvaluation}
                    disabled={evaluating}
                  >
                    {evaluating ? 'Evaluando...' : 'Enviar Evaluación'}
                  </button>
                </div>
              ) : (
                <div className="evaluation-result">
                  <h3>✓ Evaluación Completada</h3>
                  <div className="result-item">
                    <span className="label">Decisión:</span>
                    <span className="value">{DIMENSION_LABELS[evaluationResult.decision]?.label}</span>
                  </div>
                  <div className="result-item">
                    <span className="label">Estado de Elegibilidad:</span>
                    <span className="value">{evaluationResult.eligibility_status}</span>
                  </div>
                  <div className="result-item">
                    <span className="label">Resultado de Duplicados:</span>
                    <span className="value">{evaluationResult.duplicate_result}</span>
                  </div>
                  <div className="result-item">
                    <span className="label">ID de Evaluación:</span>
                    <span className="value">{evaluationResult.evaluation_id}</span>
                  </div>
                  <p className="info-text">Recargando lista de candidatos...</p>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
