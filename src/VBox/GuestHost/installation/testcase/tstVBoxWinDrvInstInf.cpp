/* $Id: tstVBoxWinDrvInstInf.cpp 114215 2026-05-29 14:41:41Z andreas.loeffler@oracle.com $ */
/** @file
 * VirtualBox Windows driver installation tests.
 */

/*
 * Copyright (C) 2024-2025 Oracle and/or its affiliates.
 *
 * This file is part of VirtualBox base platform packages, as
 * available from https://www.virtualbox.org.
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation, in version 3 of the
 * License.
 *
 * This program is distributed in the hope that it will be useful, but
 * WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, see <https://www.gnu.org/licenses>.
 *
 * SPDX-License-Identifier: GPL-3.0-only
 */

#include <iprt/assert.h>
#include <iprt/dir.h>
#include <iprt/err.h>
#include <iprt/path.h>
#include <iprt/process.h>
#include <iprt/string.h>
#include <iprt/system.h>
#include <iprt/test.h>

#include <VBox/err.h>
#include <VBox/log.h>

#include <VBox/GuestHost/VBoxWinDrvInst.h>
#include <VBox/GuestHost/VBoxWinDrvStore.h>

#include "VBoxWinDrvCommon.h"
#include "VBoxWinDrvInstInternal.h"


/**
 * Test context to use.
 */
typedef struct VBOXWINDRVINSTTESTCTX
{
    /** Test handle. */
    RTTEST         hTest;
    /** Installer handle. */
    VBOXWINDRVINST hInst;
    /** Index of current test running.
     *  Set to UINT32_MAX if no test running (yet). */
    size_t         idxTest;
} VBOXWINDRVINSTTESTCTX;
typedef VBOXWINDRVINSTTESTCTX *PVBOXWINDRVINSTTESTCTX;

/**
 * Expected results for a single test.
 */
typedef struct VBOXWINDRVINSTTESTRES
{
    /** Number of errors occurred for this test. */
    unsigned cErrors;
} VBOXWINDRVINSTTESTRES;

/**
 * A single test.
 */
typedef struct VBOXWINDRVINSTTEST
{
    /** INF file to use for testing. */
    const char             *pszFile;
    /** (Un)installation flags. */
    uint32_t                fFlags;
    /** Expected overall result of the test. */
    int                     rc;
    /** INF test parameters.
     *  These contain the expected results. */
    VBOXWINDRVINFPARMS      Parms;
    /** Test result(s). Must come last due to array initialization. */
    VBOXWINDRVINSTTESTRES   Result;
} VBOXWINDRVINSTTEST;
typedef VBOXWINDRVINSTTEST *PVBOXWINDRVINSTTEST;

/**
 * Test definitions.
 */
VBOXWINDRVINSTTEST g_aTests[] =
{
    /**
     * Failing tests.
     */
    /** File does not exist. */
    { "testInstallFileDoesNotExist.inf", VBOX_WIN_DRIVERINSTALL_F_NONE, VERR_FILE_NOT_FOUND },
    /** File exists but empty. */
    { "testInstallEmpty.inf", VBOX_WIN_DRIVERINSTALL_F_NONE, VERR_INSTALLATION_FAILED /* ERROR_GENERAL_SYNTAX */ },
    /** Does not have an Version section and/or signature. */
    { "testInstallWrongInfStyle.inf", VBOX_WIN_DRIVERINSTALL_F_NONE, VERR_INSTALLATION_FAILED /* ERROR_WRONG_INF_STYLE */ },
    /** Does neither have a DefaultInstall nor a Manufacturer section. */
    { "testInstallNoManufacturerOrDefaultInstall.inf", VBOX_WIN_DRIVERINSTALL_F_NONE, VERR_INVALID_PARAMETER /* ERROR_WRONG_INF_STYLE */ },
    /** Both, a Manufacturer section *and* a DefaultInstall section are present, which is invalid. */
    { "testInstallManufacturerAndDefaultInstall.inf", VBOX_WIN_DRIVERINSTALL_F_NONE, VERR_INVALID_PARAMETER /* ERROR_WRONG_INF_STYLE */ },
    /** Manufacturer section is present, but no model section. */
    { "testInstallManufacturerButNoModelSection.inf", VBOX_WIN_DRIVERINSTALL_F_NONE, VERR_NOT_FOUND },
    /** Manufacturer section + model present, but bogus / invalid architecture. */
    { "testInstallManufacturerInvalidArch.inf", VBOX_WIN_DRIVERINSTALL_F_NONE, VERR_PLATFORM_ARCH_NOT_SUPPORTED },
    /**
     * Succeeding tests.
     */
    /** Default section is present, but no model section.
     *  This actually is valid and has to succeed. */
    { "testInstallDefaultInstallButNoModelSection.inf", VBOX_WIN_DRIVERINSTALL_F_NONE,
      VINF_SUCCESS, { NULL /* Model (Service) */, NULL /* PnP ID*/, L"DefaultInstall" /* Section */ } },
    /** Test whether we detect the service within in a primitive driver. */
    { "testInstallDefaultInstallWithServiceSection.inf", VBOX_WIN_DRIVERINSTALL_F_NONE, VINF_SUCCESS },
    /** Manufacturer, model and section given. */
    { "testInstallManufacturerWithModelSection.inf", VBOX_WIN_DRIVERINSTALL_F_NONE,
      VINF_SUCCESS, { L"VBoxTest.NTAMD64" /* Model */, L"PCI\\VEN_80ee&DEV_cafe" /* PnP ID */,  L"VBoxTest" /* Section */ } }
};
/** Pointer to test definitions. */
typedef VBOXWINDRVINSTTEST *PVBOXWINDRVINSTTEST;

/**
 * Logging callback for the Windows driver (un)installation code.
 */
static DECLCALLBACK(void) tstVBoxDrvInstLogCallback(VBOXWINDRIVERLOGTYPE enmType, const char *pszMsg, void *pvUser)
{
    PVBOXWINDRVINSTTESTCTX pCtx = (PVBOXWINDRVINSTTESTCTX)pvUser;

    RTTestPrintf(pCtx->hTest, RTTESTLVL_ALWAYS, "%s\n", pszMsg);

    switch (enmType)
    {
        case VBOXWINDRIVERLOGTYPE_ERROR:
        {
            if (pCtx->idxTest == UINT32_MAX) /* No test defined? Must be an error in the actual framework. */
                RTTestFailed(pCtx->hTest, "%s", pszMsg);
            else /* Just count the error here. If that actually is a not expected error is up to the test later then. */
                g_aTests[pCtx->idxTest].Result.cErrors++;
            break;
        }

        default:
            break;
    }
}

static int tstVBoxDrvInstTestOne(PVBOXWINDRVINSTTESTCTX pCtx, const char *pszInfFile, PVBOXWINDRVINSTTEST pTest)
{
    pTest->fFlags |= /* Only run in dry-mode. */
                     VBOX_WIN_DRIVERINSTALL_F_DRYRUN
                     /* Don't destroy the (un)installation parameters for later inspection (see below). */
                   | VBOX_WIN_DRIVERINSTALL_F_NO_DESTROY;

    int rc = VBoxWinDrvInstInstall(pCtx->hInst, pszInfFile, pTest->fFlags);
    RTTEST_CHECK_MSG_RET(pCtx->hTest, rc == pTest->rc, (pCtx->hTest, "*** Error: Got %Rrc, expected %Rrc\n", rc, pTest->rc), rc);
    if (RT_FAILURE(rc)) /* Nothing to do here anymore. */
        return VINF_SUCCESS;

    PVBOXWINDRVINSTPARMS const pParms = VBoxWinDrvInstTestGetParms(pCtx->hInst);

#define CHECK_INF_PARM(a_Parm) \
    if (pTest->Parms.##a_Parm) \
    { \
        if (pParms->u.UnInstall.##a_Parm) \
        { \
            if (RTUtf16Cmp(pTest->Parms.##a_Parm, pParms->u.UnInstall.##a_Parm)) \
                RTTestFailed(pCtx->hTest, "*** Error for INF parameter %s: Got %ls, expected %ls\n", #a_Parm, pParms->u.UnInstall.##a_Parm, pTest->Parms.##a_Parm); \
        } \
        else \
            RTTestFailed(pCtx->hTest, "*** Error for INF parameter %s: Got nothing, expected %ls\n", #a_Parm, pTest->Parms.##a_Parm); \
    }

    CHECK_INF_PARM(pwszModel);
    CHECK_INF_PARM(pwszPnpId);
    CHECK_INF_PARM(pwszSection);

#undef CHECK_INF_PARM

    VBoxWinDrvInstTestParmsDestroy(pParms); /* For VBOX_WIN_DRIVERINSTALL_F_NO_DESTROY. */

    return VINF_SUCCESS;
}

static int tstVBoxDrvInstTestPath(PVBOXWINDRVINSTTESTCTX pCtx, const char *pszPath)
{
    for (size_t i = 0; i < RT_ELEMENTS(g_aTests); i++)
    {
        pCtx->idxTest = i; /* Set current test index for callback. */

        RTTestSubF(pCtx->hTest, "Test #%u", pCtx->idxTest);

        char szInfPath[RTPATH_MAX];
        RTTEST_CHECK(pCtx->hTest, RTStrPrintf(szInfPath, sizeof(szInfPath), "%s", pszPath) > 0);
        RTTEST_CHECK_RC_OK(pCtx->hTest, RTPathAppend(szInfPath, sizeof(szInfPath), g_aTests[i].pszFile));
        RTTEST_CHECK_RC_OK(pCtx->hTest, tstVBoxDrvInstTestOne(pCtx, szInfPath, &g_aTests[i]));

        RTTestSubDone(pCtx->hTest);
    }

    return VINF_SUCCESS;
}

/** TESTCASE substitutes the device update and SCM lookup, never the INF parser or result handling. */
static void tstVBoxWddmInstall(RTTEST hTest, const char *pszPath)
{
    RTTestSub(hTest, "Required WDDM device and service");
    char szInfPath[RTPATH_MAX];
    int rcInit = RTPathJoin(szInfPath, sizeof(szInfPath), pszPath, "testInstallWddm.inf");
    RTTEST_CHECK_RC_OK(hTest, rcInit);
    if (RT_FAILURE(rcInit))
        return;
    VBOXWINDRVINST hInst;
    rcInit = VBoxWinDrvInstCreateEx(&hInst, 0, NULL, NULL);
    RTTEST_CHECK_RC_OK(hTest, rcInit);
    if (RT_FAILURE(rcInit))
        return;
    static const struct
    {
        uint32_t dwUpdate;
        uint32_t dwService;
        bool     fReboot;
        int      rcExpected;
    } s_aCases[] =
    {
        { ERROR_NO_SUCH_DEVINST,       0,                               false, VERR_INSTALLATION_FAILED },
        { ERROR_NO_DRIVER_SELECTED,    0,                               false, VERR_INSTALLATION_FAILED },
        { ERROR_NO_MORE_ITEMS,         0,                               false, VERR_INSTALLATION_FAILED },
        { (uint32_t)CERT_E_UNTRUSTEDROOT, 0,                            false, VERR_INSTALLATION_FAILED },
        { 0,                           ERROR_SERVICE_DOES_NOT_EXIST,    true,  VERR_INSTALLATION_FAILED },
        { 0,                           ERROR_SERVICE_MARKED_FOR_DELETE, false, VERR_INSTALLATION_FAILED },
        { 0,                           ERROR_SERVICE_CANNOT_ACCEPT_CTRL, false, VERR_INSTALLATION_FAILED },
        { 0,                           ERROR_ACCESS_DENIED,             false, VERR_INSTALLATION_FAILED },
        { 0,                           ERROR_SERVICE_NOT_ACTIVE,        false, VERR_INSTALLATION_FAILED },
        /* Reuse one handle. Neither previous errors nor reboot requests may leak into a later call. */
        { 0,                           0,                               true,  VINF_REBOOT_NEEDED },
        { 0,                           0,                               false, VINF_SUCCESS }
    };
    for (size_t i = 0; i < RT_ELEMENTS(s_aCases); i++)
    {
        VBoxWinDrvInstTestWddmResult(hInst, s_aCases[i].dwUpdate, s_aCases[i].dwService, s_aCases[i].fReboot);
        int const rc = VBoxWinDrvInstInstall(hInst, szInfPath, VBOX_WIN_DRIVERINSTALL_F_REQUIRE_WDDM);
        RTTEST_CHECK_RC(hTest, rc, s_aCases[i].rcExpected);
    }

    VBoxWinDrvInstTestWddmResult(hInst, 0, 0, false, SERVICE_KERNEL_DRIVER, SERVICE_STOPPED);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInfPath, VBOX_WIN_DRIVERINSTALL_F_REQUIRE_WDDM), VERR_INSTALLATION_FAILED);
    VBoxWinDrvInstTestWddmResult(hInst, 0, 0, true, SERVICE_KERNEL_DRIVER, SERVICE_STOPPED);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInfPath, VBOX_WIN_DRIVERINSTALL_F_REQUIRE_WDDM), VINF_REBOOT_NEEDED);
    VBoxWinDrvInstTestWddmResult(hInst, 0, 0, true, SERVICE_KERNEL_DRIVER, SERVICE_STOP_PENDING);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInfPath, VBOX_WIN_DRIVERINSTALL_F_REQUIRE_WDDM), VERR_INSTALLATION_FAILED);
    VBoxWinDrvInstTestWddmResult(hInst, 0, 0, false, SERVICE_WIN32_OWN_PROCESS);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInfPath, VBOX_WIN_DRIVERINSTALL_F_REQUIRE_WDDM), VERR_INSTALLATION_FAILED);
    VBoxWinDrvInstTestWddmResult(hInst, 0, 0, true, SERVICE_KERNEL_DRIVER, SERVICE_RUNNING, SERVICE_DISABLED);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInfPath, VBOX_WIN_DRIVERINSTALL_F_REQUIRE_WDDM), VERR_INSTALLATION_FAILED);
    VBoxWinDrvInstTestWddmResult(hInst, 0, 0, false, SERVICE_KERNEL_DRIVER, SERVICE_RUNNING, SERVICE_DEMAND_START,
                                 L"\\SystemRoot\\System32\\drivers\\other.sys");
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInfPath, VBOX_WIN_DRIVERINSTALL_F_REQUIRE_WDDM), VERR_INSTALLATION_FAILED);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstallEx(hInst, szInfPath, NULL, "PCI\\VEN_80EE&DEV_CAFE",
                                                   VBOX_WIN_DRIVERINSTALL_F_REQUIRE_WDDM), VERR_INVALID_PARAMETER);
    VBoxWinDrvInstDestroy(hInst);
    RTTestSubDone(hTest);
}

/** Use real INF discovery and public entry points. Only OS writes are substituted. */
static void tstVBoxGenericInf(RTTEST hTest, const char *pszPath)
{
    RTTestSub(hTest, "Generic INF failures and optional services");
    char szInf[RTPATH_MAX];
    char szPnp[RTPATH_MAX];
    int rc = RTPathJoin(szInf, sizeof(szInf), pszPath, "testInstallGenericSections.inf");
    if (RT_SUCCESS(rc))
        rc = RTPathJoin(szPnp, sizeof(szPnp), pszPath, "testInstallWddm.inf");
    VBOXWINDRVINST hInst;
    if (RT_SUCCESS(rc))
        rc = VBoxWinDrvInstCreateEx(&hInst, 0, NULL, NULL);
    RTTEST_CHECK_RC_OK(hTest, rc);
    if (RT_FAILURE(rc))
        return;

    /* A failed SetupOpenInfFileW must not publish success with an invalid handle. */
    PRTUTF16 pwszInf = NULL;
    rc = RTStrToUtf16(szInf, &pwszInf);
    RTTEST_CHECK_RC_OK(hTest, rc);
    if (RT_SUCCESS(rc))
    {
        RTUTF16 wszWrongClass[] = L"Display";
        HINF hInf = INVALID_HANDLE_VALUE;
        RTTEST_CHECK_RC(hTest, VBoxWinDrvInfOpenEx(pwszInf, wszWrongClass, &hInf), VERR_INSTALLATION_FAILED);
        RTTEST_CHECK(hTest, hInf == INVALID_HANDLE_VALUE);
        if (hInf != INVALID_HANDLE_VALUE)
            VBoxWinDrvInfClose(hInf);
        SetLastError(ERROR_ACCESS_DENIED);
        RTTEST_CHECK_RC(hTest, VBoxWinDrvInfOpenEx(pwszInf, NULL, &hInf), VINF_SUCCESS);
        RTTEST_CHECK(hTest, hInf != INVALID_HANDLE_VALUE);
        if (hInf != INVALID_HANDLE_VALUE)
            VBoxWinDrvInfClose(hInf);
        RTUtf16Free(pwszInf);
    }

    VBOXWINDRVINFTEST Ops;
    VBoxWinDrvInstTestInfOps(hInst, &Ops);
    static const struct
    {
        unsigned iFail;
        uint32_t dwError;
    } s_aFailures[] =
    {
        { 1, ERROR_NOT_ENOUGH_MEMORY },
        { 2, ERROR_FILE_NOT_FOUND },
        { 2, ERROR_INVALID_FLAGS },
        { 2, ERROR_SUCCESS }, /* FALSE without a last error is still failure. */
        { 3, ERROR_BADKEY },
        { 3, ERROR_ACCESS_DENIED },
        { 4, ERROR_SECTION_NOT_FOUND }, /* A referenced service section is missing. */
        { 4, ERROR_FILE_NOT_FOUND },
        { 4, ERROR_SERVICE_MARKED_FOR_DELETE },
        { 4, ERROR_SERVICE_CANNOT_ACCEPT_CTRL },
        { 4, ERROR_ACCESS_DENIED }
    };
    for (size_t i = 0; i < RT_ELEMENTS(s_aFailures); ++i)
    {
        RT_ZERO(Ops);
        Ops.iFail = s_aFailures[i].iFail;
        Ops.dwError = s_aFailures[i].dwError;
        /* A second valid decorated section must not hide an execution failure. */
        RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInf, 0), VERR_INSTALLATION_FAILED);
        RTTEST_CHECK(hTest, Ops.cCopies == 1 && Ops.cUpdates == 0 && Ops.cSteps == Ops.iFail);
        RTTEST_CHECK(hTest, Ops.cTerminated == (Ops.iFail == 1 ? 0U : 1U));
    }

    RT_ZERO(Ops);
    Ops.dwCopyError = (uint32_t)CERT_E_UNTRUSTEDROOT;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInf, 0), VERR_INSTALLATION_FAILED);
    RTTEST_CHECK(hTest, Ops.cCopies == 1 && Ops.cSteps == 0);
    RT_ZERO(Ops);
    Ops.dwCopyError = ERROR_WRONG_INF_TYPE;
    Ops.iFail = 3;
    Ops.dwError = ERROR_BADKEY;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInf, 0), VERR_INSTALLATION_FAILED);
    RTTEST_CHECK(hTest, Ops.cCopies == 1 && Ops.cSteps == 3);

    RT_ZERO(Ops);
    Ops.fReboot = true;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInf, 0), VINF_REBOOT_NEEDED);
    RTTEST_CHECK(hTest, Ops.cSteps == 4 && Ops.cTerminated == 1);
    RT_ZERO(Ops);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstallExecuteInf(hInst, szInf, "FilesOnly", 0), VINF_SUCCESS);
    RTTEST_CHECK(hTest, !RTUtf16Cmp(Ops.wszMain, L"FilesOnly") && !Ops.wszServices[0]);
    RTTEST_CHECK(hTest, Ops.cSteps == 3 && Ops.cTerminated == 1);
    RT_ZERO(Ops);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstallExecuteInf(hInst, szInf, "Missing", 0), VERR_NOT_FOUND);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstallExecuteInf(hInst, szInf, NULL, VBOX_WIN_DRIVERINSTALL_F_DRYRUN), VINF_SUCCESS);
    RTTEST_CHECK(hTest, !Ops.cSteps && !Ops.cTerminated);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstallExecuteInf(hInst, szInf, NULL, 0), VINF_SUCCESS);
    RTTEST_CHECK(hTest, !RTUtf16Cmp(Ops.wszMain, L"DefaultInstall"));
    RTTEST_CHECK(hTest, !RTUtf16Cmp(Ops.wszServices, L"DefaultInstall.Services"));
    RTTEST_CHECK(hTest, Ops.cSteps == 4 && Ops.cTerminated == 1);

    RT_ZERO(Ops);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstallExecuteInf(hInst, szInf, "", 0), VERR_INVALID_PARAMETER);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstallExecuteInf(hInst, szInf, "FilesOnly",
                                                           VBOX_WIN_DRIVERINSTALL_F_REQUIRE_WDDM), VERR_INVALID_PARAMETER);
    RTTEST_CHECK(hTest, !Ops.cCopies && !Ops.cUpdates && !Ops.cSteps);

    char szOther[RTPATH_MAX];
    RTTEST_CHECK_RC_OK(hTest, RTPathJoin(szOther, sizeof(szOther), pszPath, "testInstallNoPnPId.inf"));
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szOther, 0), VERR_NOT_FOUND);
    RTTEST_CHECK(hTest, !Ops.cCopies && !Ops.cUpdates && !Ops.cSteps);
    RTTEST_CHECK_RC_OK(hTest, RTPathJoin(szOther, sizeof(szOther), pszPath, "testInstallFilesOnly.inf"));
    Ops.fDelayedCopy = true;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szOther, 0), VINF_REBOOT_NEEDED);
    RTTEST_CHECK(hTest, Ops.cCopies == 1 && Ops.cSteps == 3 && Ops.cTerminated == 1);
    RT_ZERO(Ops);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstallExecuteInf(hInst, szOther, NULL, 0), VINF_SUCCESS);
    RTTEST_CHECK(hTest, !RTUtf16ICmp(Ops.wszMain, L"DefaultInstall.NTAMD64") && !Ops.wszServices[0]);
    RTTEST_CHECK(hTest, Ops.cSteps == 3 && Ops.cTerminated == 1);
    RT_ZERO(Ops);
    Ops.fDelayedCopy = true;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInf, 0), VINF_REBOOT_NEEDED);
    RTTEST_CHECK(hTest, Ops.cSteps == 4);
    RT_ZERO(Ops);
    Ops.fDelayedCopy = true;
    Ops.iFail = 4;
    Ops.dwError = ERROR_FILE_NOT_FOUND;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInf, 0), VERR_INSTALLATION_FAILED);
    RTTEST_CHECK(hTest, Ops.cSteps == 4);

    RT_ZERO(Ops);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstUninstallExecuteInf(hInst, szInf, "Missing", 0), VERR_NOT_FOUND);
    RTTEST_CHECK(hTest, !Ops.cSteps && !Ops.cTerminated);
    Ops.iFail = 4;
    Ops.dwError = ERROR_ACCESS_DENIED;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstUninstallExecuteInf(hInst, szInf, "DefaultUninstall", 0), VERR_INSTALLATION_FAILED);
    RTTEST_CHECK(hTest, !RTUtf16Cmp(Ops.wszMain, L"DefaultUninstall"));
    RTTEST_CHECK(hTest, !RTUtf16Cmp(Ops.wszServices, L"DefaultUninstall.Services"));
    RTTEST_CHECK(hTest, Ops.cSteps == 4 && Ops.cTerminated == 1);
    RT_ZERO(Ops);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstUninstallExecuteInf(hInst, szInf, NULL, 0), VINF_SUCCESS);
    RTTEST_CHECK(hTest, !RTUtf16Cmp(Ops.wszMain, L"DefaultUninstall"));
    RTTEST_CHECK(hTest, !RTUtf16Cmp(Ops.wszServices, L"DefaultUninstall.Services"));
    RTTEST_CHECK(hTest, Ops.cSteps == 4 && Ops.cTerminated == 1);

    RT_ZERO(Ops);
    RTTEST_CHECK_RC_OK(hTest, RTPathJoin(szOther, sizeof(szOther), pszPath, "testInstallDefaultInstallWithServiceSection.inf"));
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szOther, 0), VINF_SUCCESS);
    RTTEST_CHECK(hTest, !RTUtf16Cmp(Ops.wszMain, L"DefaultInstall"));
    RTTEST_CHECK(hTest, !RTUtf16ICmp(Ops.wszServices, L"DefaultInstall.NTAMD64.Services") && Ops.cSteps == 4);

    /* Device installs must not replay the DDInstall section without a device context. */
    RT_ZERO(Ops);
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szPnp, 0), VINF_SUCCESS);
    RTTEST_CHECK(hTest, Ops.cUpdates == 1 && !Ops.cCopies && !Ops.cSteps);
    RT_ZERO(Ops);
    Ops.dwUpdateError = ERROR_NO_DRIVER_SELECTED;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szPnp, 0), VERR_INSTALLATION_FAILED);
    RTTEST_CHECK(hTest, Ops.cUpdates == 1 && !Ops.cCopies && !Ops.cSteps);
    RT_ZERO(Ops);
    Ops.dwUpdateError = ERROR_NO_SUCH_DEVINST;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szPnp, 0), VINF_SUCCESS);
    RTTEST_CHECK(hTest, Ops.cUpdates == 1 && Ops.cCopies == 1 && !Ops.cSteps);
    RT_ZERO(Ops);
    Ops.dwUpdateError = ERROR_NO_SUCH_DEVINST;
    Ops.dwCopyError = ERROR_WRONG_INF_TYPE;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szPnp, 0), VERR_INSTALLATION_FAILED);
    RTTEST_CHECK(hTest, Ops.cUpdates == 1 && Ops.cCopies == 1 && !Ops.cSteps);

    VBoxWinDrvInstSetOsVersion(hInst, RTSYSTEM_MAKE_NT_VERSION(99, 0, 0));
    RT_ZERO(Ops);
    Ops.dwUpdateError = ERROR_LINE_NOT_FOUND;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szPnp, 0), VERR_INSTALLATION_FAILED);
    RTTEST_CHECK(hTest, Ops.cUpdates == 1 && !Ops.cSteps);
    RT_ZERO(Ops);
    Ops.dwUpdateError = ERROR_LINE_NOT_FOUND;
    Ops.iFail = 4;
    Ops.dwError = ERROR_ACCESS_DENIED;
    RTTEST_CHECK_RC(hTest, VBoxWinDrvInstInstall(hInst, szInf, 0), VERR_INSTALLATION_FAILED);
    RTTEST_CHECK(hTest, Ops.cUpdates == 1 && Ops.cSteps == 4);

    VBoxWinDrvInstTestInfOps(hInst, NULL);
    VBoxWinDrvInstDestroy(hInst);
    RTTestSubDone(hTest);
}

int main(int argc, char **argv)
{
    /*
     * Init the runtime, test and say hello.
     */
    RTTEST hTest;
    int rc = RTTestInitAndCreate("tstVBoxWinDrvInstInf", &hTest);
    if (rc)
        return rc;
    RTTestBanner(hTest);

    /* Simply create + destroy. */
    VBOXWINDRVINST hWinDrvInst;
    RTTEST_CHECK_RC_OK(hTest, VBoxWinDrvInstCreateEx(&hWinDrvInst, 4 /* Verbosity */, NULL, NULL /* pvUser */));
    VBoxWinDrvInstDestroy(hWinDrvInst);

    /* Run all tests. */
    do
    {
        char szTestPath[RTPATH_MAX];

        if (argc < 2)
        {
            RTTEST_CHECK_BREAK(hTest, RTProcGetExecutablePath(szTestPath, sizeof(szTestPath)) != NULL);
            RTPathStripFilename(szTestPath);
            RTTEST_CHECK_RC_OK_BREAK(hTest, RTPathAppend(szTestPath, sizeof(szTestPath), "inf"));
        }
        else
        {
            RTTestPrintf(hTest, RTTESTLVL_ALWAYS, "Warning: Custom directory specified\n");
            RTTEST_CHECK_BREAK(hTest, RTStrPrintf(szTestPath, sizeof(szTestPath), "%s", argv[1]) > 0);
        }

        RTTestPrintf(hTest, RTTESTLVL_ALWAYS, "Test directory: %s\n", szTestPath);

        VBOXWINDRVINSTTESTCTX Ctx = { 0 };
        Ctx.idxTest = UINT32_MAX;
        Ctx.hTest   = hTest;

        RTTEST_CHECK_RC_OK_BREAK(hTest, VBoxWinDrvInstCreateEx(&hWinDrvInst, 4 /* Verbosity */,
                                                               &tstVBoxDrvInstLogCallback, &Ctx /* pvUser */));
        Ctx.hInst   = hWinDrvInst;

        rc = tstVBoxDrvInstTestPath(&Ctx, szTestPath);
        tstVBoxWddmInstall(hTest, szTestPath);
        tstVBoxGenericInf(hTest, szTestPath);

        VBoxWinDrvInstDestroy(hWinDrvInst);

    } while (0);

    /*
     * Run the test.
     */
    return RTTestSummaryAndDestroy(hTest);
}

