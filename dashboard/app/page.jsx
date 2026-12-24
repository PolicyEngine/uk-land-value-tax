"use client";

import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import BaselineTab from "../src/components/BaselineTab";
import ConstituencyTab from "../src/components/constituency/ConstituencyTab";
import MethodologyTab from "../src/components/MethodologyTab";
import ReformTab from "../src/components/ReformTab";

const TAB_OPTIONS = [
  { id: "reform", label: "Reform" },
  { id: "constituencies", label: "Constituencies" },
  { id: "baseline", label: "Land baseline" },
  { id: "methodology", label: "Methodology" },
];

function getInitialTab(tabParam) {
  if (TAB_OPTIONS.some((tab) => tab.id === tabParam)) {
    return tabParam;
  }
  return "reform";
}

function Dashboard() {
  const searchParams = useSearchParams();
  const router = useRouter();

  const activeTab = getInitialTab(searchParams.get("tab"));
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    async function loadData() {
      try {
        const response = await fetch(`${process.env.NEXT_PUBLIC_BASE_PATH || ""}/data/lvt_results.json`);
        if (!response.ok) {
          throw new Error("lvt_results.json not found");
        }
        const json = await response.json();
        setData(json);
      } catch (err) {
        setError(err.message);
      } finally {
        setLoading(false);
      }
    }

    loadData();
  }, []);

  function handleTabChange(tab) {
    if (tab === activeTab) return;
    if (tab === "reform") {
      router.replace("/", { scroll: false });
      return;
    }
    router.replace(`/?tab=${tab}`, { scroll: false });
  }

  return (
    <div className="app-shell min-h-screen">
      <header className="title-row">
        <div className="mx-auto flex max-w-[1400px] items-center justify-between px-6 py-4 md:px-8">
          <h1>Council tax to land value tax reform dashboard</h1>
        </div>
      </header>

      <main className="relative z-[1] mx-auto max-w-[1400px] px-6 py-10 md:px-8 md:py-12">
        <div className="animate-[fadeIn_0.4s_ease-out]">
          {activeTab === "constituencies" ? (
            <p className="mb-3 text-[1.05rem] leading-relaxed text-slate-600">
              Compare how household income changes across Great Britain under two land value tax scenarios.
              The model excludes domestic rates in Northern Ireland.
            </p>
          ) : (
            <>
              <p className="mb-3 text-[1.05rem] leading-relaxed text-slate-600">
                PolicyEngine estimates the revenue and distributional effects of
                replacing council tax with an annual land value tax in the UK.
                Explore the reform results, land-value baseline, and modelling
                assumptions in one place. Replacing council tax with a land value
                tax is already part of the UK policy debate — the{" "}
                <a
                  href="https://commonslibrary.parliament.uk/research-briefings/sn06558/"
                  target="_blank"
                  rel="noreferrer"
                >
                  House of Commons Library
                </a>{" "}
                notes longstanding support for the idea, and the{" "}
                <a
                  href="https://www.greenparty.org.uk/app/uploads/2024/06/Green-Party-2024-General-Election-Manifesto-Long-version-with-cover.pdf"
                  target="_blank"
                  rel="noreferrer"
                >
                  Green Party&apos;s 2024 manifesto
                </a>{" "}
                backs a long-term transition.
              </p>
              <p className="text-sm leading-relaxed text-slate-500">
                <strong>As of 1 May 2026.</strong>{" "}
                These results come from PolicyEngine UK (policyengine-uk, model
                version not recorded) and the 2023-24 enhanced Family Resources
                Survey. Later changes to the model aren&apos;t included.
              </p>
            </>
          )}
        </div>

        <div className="mb-8 mt-8 flex w-fit flex-wrap border-b-2 border-slate-200">
          {TAB_OPTIONS.map((tab) => (
            <button
              key={tab.id}
              className={`tab-button ${activeTab === tab.id ? "active" : ""}`}
              onClick={() => handleTabChange(tab.id)}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {activeTab === "constituencies" ? (
          <ConstituencyTab
            searchParams={searchParams}
            onNavigate={(url, { replace = false } = {}) => router[replace ? "replace" : "push"](url, { scroll: false })}
          />
        ) : (
          <>
            {error && (
              <p className="rounded-2xl border border-red-200 bg-red-50 p-6 text-sm text-red-700">
                Error: {error}
              </p>
            )}
            {loading && !error && (
              <p className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-500">
                Loading data...
              </p>
            )}

            {!loading && !error && data && (
              <>
                {activeTab === "reform" && <ReformTab data={data} />}
                {activeTab === "baseline" && <BaselineTab data={data} />}
                {activeTab === "methodology" && <MethodologyTab data={data} />}
              </>
            )}
          </>
        )}

        <footer className="mt-12 border-t border-slate-200 pt-8 text-center text-sm text-slate-500">
          <p>
            Replication code:{" "}
            <a
              href="https://github.com/PolicyEngine/uk-land-value-tax"
              target="_blank"
              rel="noreferrer"
            >
              PolicyEngine/uk-land-value-tax
            </a>
            .
          </p>
        </footer>
      </main>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense
      fallback={
        <p className="p-12 text-center text-slate-500">Loading...</p>
      }
    >
      <Dashboard />
    </Suspense>
  );
}
