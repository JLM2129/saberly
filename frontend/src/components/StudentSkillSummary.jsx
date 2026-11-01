import { useEffect, useState } from 'react';
import api from '../services/api';
import './StudentSkillSummary.css';

const trendLabels = {
    improving: 'Mejorando',
    stable: 'Estable',
    declining: 'Necesita atención',
    insufficient: 'Aún sin tendencia',
};

export default function StudentSkillSummary() {
    const [skills, setSkills] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState(false);

    useEffect(() => {
        let active = true;
        api.get('/estadisticas/student-model/')
            .then(({ data }) => {
                if (active) setSkills(data);
            })
            .catch(() => {
                if (active) setError(true);
            })
            .finally(() => {
                if (active) setLoading(false);
            });
        return () => { active = false; };
    }, []);

    return (
        <section className="student-skill-summary" aria-labelledby="student-skill-title">
            <div className="student-skill-summary__heading">
                <div>
                    <p className="student-skill-summary__eyebrow">Mi aprendizaje</p>
                    <h2 id="student-skill-title">Habilidades trabajadas</h2>
                </div>
            </div>
            {loading ? (
                <p className="student-skill-summary__muted">Cargando progreso...</p>
            ) : error ? (
                <p className="student-skill-summary__muted">No se pudo cargar tu progreso en este momento.</p>
            ) : skills.length === 0 ? (
                <p className="student-skill-summary__muted">Cuando completes actividades, aquí verás lo que has ido aprendiendo.</p>
            ) : (
                <div className="student-skill-summary__list">
                    {skills.map((skill) => (
                        <article className="student-skill-summary__row" key={skill.skill_key}>
                            <div className="student-skill-summary__skill">
                                <strong>{skill.skill}</strong>
                                {skill.area && <span>{skill.area}</span>}
                            </div>
                            <div className="student-skill-summary__mastery">
                                <span>{skill.mastery_label}</span>
                                {skill.mastery_label !== 'Evidencia insuficiente' && (
                                    <div className="student-skill-summary__meter" role="img" aria-label={`Nivel estimado ${skill.mastery_score}%`}>
                                        <span style={{ width: `${skill.mastery_score}%` }} />
                                    </div>
                                )}
                            </div>
                            <div className="student-skill-summary__evidence">
                                <strong>{skill.attempts_total}</strong>
                                <span>{skill.attempts_total === 1 ? 'evidencia' : 'evidencias'}</span>
                            </div>
                            <div className="student-skill-summary__trend">
                                <span>{trendLabels[skill.trend] || trendLabels.insufficient}</span>
                                <small>{skill.confidence_score < 35 ? 'Seguimos reuniendo información' : `Precisión reciente ${skill.recent_precision}%`}</small>
                            </div>
                        </article>
                    ))}
                </div>
            )}
        </section>
    );
}